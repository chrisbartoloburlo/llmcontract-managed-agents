"""Trajectory generator: Claude Managed Agents + live protocol gating.

The hosted counterpart to `llmcontract-playwright-mcp`'s generator. Instead of
running the agent loop locally over a stdio MCP server, this drives a
**Managed Agents session** (server-side loop) and attaches a
``ManagedAgentsMonitor`` so the protocol is enforced as a *gate*: a tool call
that would violate the contract is denied via ``user.tool_confirmation``
before the sandbox runs it.

Every session event is teed to JSONL (one record per event) so `extract.py`
and `replay.py` can analyse the run offline — including a per-tool record of
the gate decision (allow / deny) that `MonitoredClient`-style post-hoc
detection cannot produce.

    export ANTHROPIC_API_KEY=...
    python3 -m src.generate \\
        --task tasks/001_refactor_helper.txt \\
        --protocol read_before_write \\
        --model claude-opus-4-8 \\
        --enforce deny \\
        --out trajectories/spike

── LIVE-API SEAM ────────────────────────────────────────────────────────────
The agent/environment/session creation calls and the SSE stream use the
Managed Agents beta surface (``managed-agents-2026-04-01``). They match the
current docs but have not been run against the live API here; smoke-test with
real credentials before trusting generated numbers. The projection + gating
*logic* is covered by unit tests in the `llmcontract` package.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import anthropic

from llmcontract import Monitor
from llmcontract.integration.managed_agents import ManagedAgentsMonitor

from src.extract import tool_only_projection


BETA = "managed-agents-2026-04-01"

SYSTEM_PROMPT = (
    "You are a coding agent operating in a sandbox. Complete the user's task "
    "using the available tools, then summarise what you did. Be efficient."
)


def _load_dotenv(path: Path = Path(".env")) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_protocol(name: str) -> str:
    """Import ``protocols/<name>.py`` and return its ``PROTOCOL`` string."""
    mod = importlib.import_module(f"protocols.{name}")
    return mod.PROTOCOL


def run_task(
    task_text: str,
    task_id: str,
    protocol_name: str,
    model: str,
    enforce: str,
    out_path: Path,
) -> None:
    _load_dotenv()
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY not set. Export it or use a .env file.")

    protocol = load_protocol(protocol_name)
    client = anthropic.Anthropic(default_headers={"anthropic-beta": BETA})

    out_path.parent.mkdir(parents=True, exist_ok=True)
    fh = out_path.open("w")

    def log(record: dict[str, Any]) -> None:
        fh.write(json.dumps(record, default=repr) + "\n")
        fh.flush()

    log({
        "type": "meta",
        "task_id": task_id,
        "model": model,
        "protocol": protocol_name,
        "enforce": enforce,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "task_text": task_text,
    })

    # 1. Agent — tools set to always_ask so every tool call pauses for a gate.
    agent = client.beta.agents.create(
        name=f"llmcontract-{protocol_name}",
        model=model,
        system=SYSTEM_PROMPT,
        tools=[{
            "type": "agent_toolset_20260401",
            "default_config": {"permission_policy": {"type": "always_ask"}},
        }],
    )
    # 2. Environment — Anthropic-managed cloud sandbox.
    env = client.beta.environments.create(
        name=f"llmcontract-{task_id}",
        config={"type": "cloud", "networking": {"type": "unrestricted"}},
    )
    # 3. Session.
    session = client.beta.sessions.create(agent=agent.id, environment_id=env.id)
    log({"type": "session", "agent_id": agent.id, "environment_id": env.id,
         "session_id": session.id})

    monitor = Monitor(protocol)

    def on_event(event: Any, direction: str, label: str, result: Any) -> None:
        # Record the event id so offline replay can exclude tool calls that
        # were *denied* (they appear in the raw stream but never executed).
        eid = event.get("id") if isinstance(event, dict) else getattr(event, "id", None)
        log({"type": "decision", "direction": direction, "label": label,
             "result": type(result).__name__, "event_id": eid,
             "expected": list(getattr(result, "expected", []) or [])})

    gate = ManagedAgentsMonitor(
        client, session.id, monitor,
        projection=tool_only_projection,   # study is scoped to the agent↔tool layer
        on_violation=enforce, on_event=on_event,
    )

    # Kick off the task, then let the gate drive the session to completion.
    client.beta.sessions.events.send(session.id, events=[{
        "type": "user.message",
        "content": [{"type": "text", "text": task_text}],
    }])

    def teed_stream():
        with client.beta.sessions.events.stream(session.id) as stream:
            for event in stream:
                log({"type": "event", "event": _plain(event)})
                yield event

    try:
        gate.run(teed_stream())
        log({"type": "summary", "trace": monitor.trace,
             "halted": monitor.is_halted, "terminal": monitor.is_terminal,
             "ended_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    finally:
        _cleanup(client, session.id, env.id, agent.id, log)
        fh.close()


def _cleanup(client, session_id, env_id, agent_id, log) -> None:
    """Interrupt, wait for the session to idle, then delete the session,
    environment and agent so a sweep doesn't accumulate resources.

    Sessions can only be deleted once they are no longer running, and
    ``user.interrupt`` is async — so poll the status briefly before deleting.
    """
    try:
        client.beta.sessions.events.send(session_id, events=[{"type": "user.interrupt"}])
    except Exception:
        pass
    for _ in range(20):
        try:
            status = getattr(client.beta.sessions.retrieve(session_id), "status", None)
            if status in ("idle", "pending", "archived", None):
                break
        except Exception:
            break
        time.sleep(1)
    # Sessions/environments support delete; agents only support archive (they
    # are lightweight configs that don't bill, so archiving is enough).
    for label, call in (
        ("session", lambda: client.beta.sessions.delete(session_id)),
        ("environment", lambda: client.beta.environments.delete(env_id)),
        ("agent", lambda: client.beta.agents.archive(agent_id)),
    ):
        try:
            call()
        except Exception as e:
            log({"type": "cleanup_error", "resource": label, "error": repr(e)[:300]})


def _plain(event: Any) -> Any:
    """Best-effort conversion of an SDK event object to a JSON-safe dict."""
    if isinstance(event, dict):
        return event
    for attr in ("model_dump", "to_dict", "dict"):
        fn = getattr(event, attr, None)
        if callable(fn):
            try:
                return fn()
            except Exception:  # pragma: no cover - defensive
                pass
    return {k: getattr(event, k) for k in dir(event)
            if not k.startswith("_") and not callable(getattr(event, k))}


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--task", required=True, type=Path)
    p.add_argument("--protocol", default="read_before_write")
    p.add_argument("--model", default="claude-opus-4-8")
    p.add_argument("--enforce", default="deny",
                   choices=["deny", "correct", "interrupt", "raise", "log"])
    p.add_argument("--out", type=Path, default=Path("trajectories"))
    p.add_argument("--run-id", default=time.strftime("%Y%m%d-%H%M%S"))
    args = p.parse_args(argv[1:])

    task_id = args.task.stem
    out_path = args.out / f"{task_id}__{args.model}__{args.run_id}.jsonl"
    run_task(args.task.read_text().strip(), task_id, args.protocol,
             args.model, args.enforce, out_path)
    print(f"wrote {out_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
