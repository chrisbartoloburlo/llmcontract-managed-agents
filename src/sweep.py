"""Aggregate replay results across many trajectories, grouped by model.

    python3 -m src.sweep trajectories/spike

Prints a per-(model, protocol, enforce) table of how many runs stayed clean,
how many contained a detected (executed) violation, and how many tool calls
were gated (denied before execution) — the headline the hosted study exists to
produce, comparable to the local Playwright numbers.
"""

from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

from src.extract import load_trajectory
from src.replay import replay


def _iter_trajectories(roots: list[Path]):
    for root in roots:
        if root.is_dir():
            yield from sorted(root.rglob("*.jsonl"))
        else:
            yield root


def main(argv: list[str]) -> int:
    roots = [Path(a) for a in argv[1:]] or [Path("trajectories")]
    files = list(_iter_trajectories(roots))
    if not files:
        print("no trajectories found", file=sys.stderr)
        return 1

    # key = (model, protocol, enforce)
    groups: dict[tuple, dict] = defaultdict(
        lambda: {"runs": 0, "with_violation": 0, "tool_events": 0, "gated": 0}
    )
    for f in files:
        r = replay(load_trajectory(f))
        g = groups[(r.model, r.protocol, r.enforce)]
        g["runs"] += 1
        g["with_violation"] += 1 if r.detected_violations else 0
        g["tool_events"] += r.n_tool_events
        g["gated"] += r.gated_denials

    print(f"{'model':20s} {'protocol':18s} {'enforce':9s} "
          f"{'runs':>5s} {'violated':>9s} {'gated':>6s} {'tools':>6s}")
    print("-" * 80)
    for (model, proto, enforce), g in sorted(groups.items()):
        pct = (100.0 * g["with_violation"] / g["runs"]) if g["runs"] else 0.0
        print(f"{model:20s} {proto:18s} {enforce:9s} "
              f"{g['runs']:5d} {g['with_violation']:4d} ({pct:4.0f}%) "
              f"{g['gated']:6d} {g['tool_events']:6d}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
