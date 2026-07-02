"""Smoke-test the Managed Agents transport seams, one stage at a time.

The adapter's *logic* is unit-tested; what is unverified is the live beta wire
format. This script exercises each API call in isolation so a failure points at
exactly one seam, and dumps the real event schema so we can reconcile the
projection against reality.

    export ANTHROPIC_API_KEY=...        # or put it in .env
    python3 smoke_test.py --probe       # stage 1-4: dump raw events, no gating
    python3 smoke_test.py --gate        # stage 5: run the gate on read_before_write

Cost: a short session is cents (~$0.08/session-hour + a little token spend).
Each run archives+deletes its session at the end.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path

BETA = "managed-agents-2026-04-01"


def _load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, _, v = line.partition("=")
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _stage(n: int, desc: str) -> None:
    print(f"\n{'='*70}\n[stage {n}] {desc}\n{'='*70}", flush=True)


def _dump(label: str, obj) -> None:
    for attr in ("model_dump", "to_dict", "dict"):
        fn = getattr(obj, attr, None)
        if callable(fn):
            try:
                print(f"{label}: {json.dumps(fn(), indent=2, default=str)[:2000]}")
                return
            except Exception:
                pass
    print(f"{label}: {obj!r}")


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--probe", action="store_true", help="dump raw events, no gating")
    p.add_argument("--gate", action="store_true", help="run the protocol gate")
    p.add_argument("--model", default="claude-opus-4-8")
    p.add_argument("--task", default="Create a file hello.txt containing the word 'hi', then read it back.")
    p.add_argument("--max-events", type=int, default=60)
    args = p.parse_args(argv[1:])
    if not (args.probe or args.gate):
        args.probe = True

    _load_dotenv()
    if not os.environ.get("ANTHROPIC_API_KEY"):
        print("ANTHROPIC_API_KEY not set (export it or add a .env file).", file=sys.stderr)
        return 2

    _stage(0, "import SDK + construct client")
    import anthropic
    print("anthropic version:", getattr(anthropic, "__version__", "?"))
    client = anthropic.Anthropic(default_headers={"anthropic-beta": BETA})
    if not hasattr(client, "beta") or not hasattr(client.beta, "agents"):
        print("!! client.beta.agents missing — SDK too old or namespace differs.",
              file=sys.stderr)
        print("   Try: pip install -U anthropic ; check the Managed Agents quickstart.",
              file=sys.stderr)
        return 1

    agent = env = session = None
    try:
        _stage(1, "create agent (tools: always_ask so calls pause for a gate)")
        agent = client.beta.agents.create(
            name="llmcontract-smoke",
            model=args.model,
            system="You are a coding agent in a sandbox. Use tools, then summarise.",
            tools=[{
                "type": "agent_toolset_20260401",
                "default_config": {"permission_policy": {"type": "always_ask"}},
            }],
        )
        print("agent.id =", agent.id)

        _stage(2, "create environment (cloud sandbox)")
        env = client.beta.environments.create(
            name="llmcontract-smoke-env",
            config={"type": "cloud", "networking": {"type": "unrestricted"}},
        )
        print("environment.id =", env.id)

        _stage(3, "create session")
        session = client.beta.sessions.create(agent=agent.id, environment_id=env.id)
        print("session.id =", session.id)

        _stage(4, "send user.message + stream events")
        client.beta.sessions.events.send(session.id, events=[{
            "type": "user.message",
            "content": [{"type": "text", "text": args.task}],
        }])

        if args.gate:
            _run_gate(client, session.id, args.max_events)
        else:
            _probe(client, session.id, args.max_events)

    except Exception:
        print("\n!! FAILED — this is the seam to fix:\n", file=sys.stderr)
        traceback.print_exc()
        return 1
    finally:
        _cleanup(client, session)

    print("\nOK — smoke test completed.")
    return 0


def _probe(client, session_id: str, max_events: int) -> None:
    """Dump every event so we can see the real schema and confirm/deny calls."""
    seen_types: dict[str, int] = {}
    with client.beta.sessions.events.stream(session_id) as stream:
        for i, event in enumerate(stream):
            etype = getattr(event, "type", None) or (event.get("type") if isinstance(event, dict) else "?")
            seen_types[etype] = seen_types.get(etype, 0) + 1
            _dump(f"event[{i}] {etype}", event)

            # If a tool pauses for confirmation, auto-allow so the run can
            # finish; otherwise ANY idle means the agent handed control back to
            # us, so stop the probe (the SSE stream itself stays open).
            if etype == "session.status_idle":
                stop = getattr(event, "stop_reason", None) or (event.get("stop_reason") if isinstance(event, dict) else None)
                stype = getattr(stop, "type", None) or (stop.get("type") if isinstance(stop, dict) else None)
                print(f"  -> idle; stop_reason.type = {stype!r}")
                if stype == "requires_action":
                    ids = getattr(stop, "event_ids", None) or (stop.get("event_ids") if isinstance(stop, dict) else []) or []
                    print(f"  -> requires_action on {ids}; auto-allowing")
                    for eid in ids:
                        client.beta.sessions.events.send(session_id, events=[{
                            "type": "user.tool_confirmation", "tool_use_id": eid, "result": "allow",
                        }])
                else:
                    print("  -> non-actionable idle; stopping probe")
                    break
            if i + 1 >= max_events:
                print("  -> hit --max-events cap; stopping")
                break
    print("\nevent type histogram:", json.dumps(seen_types, indent=2))


def _run_gate(client, session_id: str, max_events: int) -> None:
    """Drive the real adapter over the live stream with a real protocol."""
    from llmcontract import Monitor
    from llmcontract.integration import ManagedAgentsMonitor
    from protocols.read_before_write import PROTOCOL
    from src.extract import tool_only_projection

    monitor = Monitor(PROTOCOL)

    def on_event(ev, direction, label, result):
        extra = f" expected={getattr(result, 'expected', None)}" if type(result).__name__ != "Ok" else ""
        print(f"  gate: {direction} {label} -> {type(result).__name__}{extra}")

    gate = ManagedAgentsMonitor(client, session_id, monitor,
                                projection=tool_only_projection,
                                on_violation="deny", on_event=on_event)

    def capped():
        with client.beta.sessions.events.stream(session_id) as stream:
            for i, event in enumerate(stream):
                yield event
                if i + 1 >= max_events:
                    break

    gate.run(capped())
    print("\nfinal monitor.trace:", monitor.trace)
    print("halted:", monitor.is_halted, "| terminal:", monitor.is_terminal)


def _cleanup(client, session) -> None:
    if session is None:
        return
    import time
    _stage(9, "cleanup: interrupt, wait for idle, then delete session")
    try:
        client.beta.sessions.events.send(session.id, events=[{"type": "user.interrupt"}])
    except Exception as e:
        print(f"  (interrupt failed: {e!r})")
    # A session can only be archived/deleted once it is no longer running;
    # interrupt is async, so poll its status briefly before deleting.
    for _ in range(20):
        try:
            s = client.beta.sessions.retrieve(session.id)
            status = getattr(s, "status", None)
            if status in ("idle", "pending", "archived", None):
                break
        except Exception:
            break
        time.sleep(1)
    try:
        client.beta.sessions.delete(session.id)
        print("  session deleted.")
    except Exception as e:
        print(f"  (delete failed — session may linger and bill until it idles: {e!r})")


if __name__ == "__main__":
    sys.exit(main(sys.argv))
