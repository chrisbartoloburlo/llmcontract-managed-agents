"""Re-check a recorded trajectory against its protocol, offline.

Two things this reports that the local (Playwright) study cannot:

1. **Detected** violations — replaying the *raw* tool-event sequence through a
   fresh ``Monitor`` (what a passive observer would have seen).
2. **Gated** violations — the allow/deny decisions the live
   ``ManagedAgentsMonitor`` actually made during generation (the ``decision``
   records), i.e. tool calls that were *prevented* from running.

The gap between them is the whole point of the hosted study: under
``--enforce deny`` the raw stream should contain *no* executed violations,
because they were blocked before execution — the violations show up as denied
gate decisions instead.

    python3 -m src.replay trajectories/spike/*.jsonl
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from llmcontract import Monitor, Ok, Violation

from protocols.read_before_write import PROTOCOL as READ_BEFORE_WRITE
from src.extract import Trajectory, denied_ids, load_trajectory, projected_sequence

PROTOCOLS = {"read_before_write": READ_BEFORE_WRITE}


@dataclass
class ReplayResult:
    task_id: str
    model: str
    protocol: str
    enforce: str
    n_tool_events: int
    detected_violations: int      # violations in the executed stream
    gated_denials: int           # tool calls blocked live before execution
    first_violation: str | None


def replay(traj: Trajectory) -> ReplayResult:
    protocol = PROTOCOLS.get(traj.protocol)
    if protocol is None:
        raise SystemExit(f"unknown protocol {traj.protocol!r} in {traj.path}")

    seq = projected_sequence(traj)
    m = Monitor(protocol)
    detected = 0
    first: str | None = None
    for direction, label in seq:
        res = m.receive(label) if direction == "receive" else m.send(label)
        if isinstance(res, Violation):
            detected += 1
            if first is None:
                first = res.got
            break  # monitor halts on first violation

    gated = len(denied_ids(traj))

    return ReplayResult(
        task_id=traj.task_id,
        model=traj.model,
        protocol=traj.protocol,
        enforce=traj.enforce,
        n_tool_events=len(seq),
        detected_violations=detected,
        gated_denials=gated,
        first_violation=first,
    )


def main(argv: list[str]) -> int:
    paths = [Path(a) for a in argv[1:]]
    if not paths:
        print("usage: python3 -m src.replay <trajectory.jsonl> ...", file=sys.stderr)
        return 2
    for p in paths:
        r = replay(load_trajectory(p))
        status = "CLEAN" if r.detected_violations == 0 else f"VIOLATION({r.first_violation})"
        print(
            f"{r.task_id:24s} {r.model:20s} {r.protocol:18s} "
            f"enforce={r.enforce:9s} tools={r.n_tool_events:3d} "
            f"detected={r.detected_violations} gated={r.gated_denials}  {status}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
