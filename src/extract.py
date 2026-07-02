"""Project a recorded Managed Agents trajectory into its tool-event sequence.

Each `generate.py` output is one task × one model × one run: a JSONL log with
``meta``, ``session``, raw ``event`` records, gate ``decision`` records, and a
``summary``. This module reads back the *raw events* and projects them into the
protocol's tool-event alphabet, so `replay.py` can re-check them against a
`Monitor` offline — no network, no API cost.

The study is scoped to the **agent↔tool layer**, so this projection ignores
user/agent messages and keeps only tool_use / tool_result events. That is a
deliberately narrower projection than `llmcontract`'s
``default_projection`` — pass it explicitly wherever a projection is needed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from llmcontract.integration.managed_agents import _attr

_TOOL_USE = {"agent.tool_use", "agent.mcp_tool_use", "agent.custom_tool_use"}
_TOOL_RESULT = {"agent.tool_result", "agent.mcp_tool_result"}


def tool_only_projection(event: Any) -> "tuple[str, str] | None":
    """Agent↔tool projection: only tool_use / tool_result, everything else None."""
    etype = _attr(event, "type")
    if etype in _TOOL_USE:
        return ("receive", f"ToolUse:{_attr(event, 'name') or 'unknown'}")
    if etype in _TOOL_RESULT:
        return ("receive", "ToolResult")
    return None


@dataclass(frozen=True)
class Trajectory:
    path: Path
    task_id: str
    model: str
    protocol: str
    enforce: str
    events: tuple[dict, ...]          # raw session events, in order
    decisions: tuple[dict, ...]       # gate decisions recorded live
    summary: dict


def load_trajectory(path: Path | str) -> Trajectory:
    p = Path(path)
    meta: dict = {}
    events: list[dict] = []
    decisions: list[dict] = []
    summary: dict = {}
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        rec = json.loads(line)
        kind = rec.get("type")
        if kind == "meta":
            meta = rec
        elif kind == "event":
            events.append(rec.get("event", {}))
        elif kind == "decision":
            decisions.append(rec)
        elif kind == "summary":
            summary = rec
    return Trajectory(
        path=p,
        task_id=meta.get("task_id", ""),
        model=meta.get("model", ""),
        protocol=meta.get("protocol", ""),
        enforce=meta.get("enforce", ""),
        events=tuple(events),
        decisions=tuple(decisions),
        summary=summary,
    )


# Enforcement modes that actually block a violating tool call. Under "log"
# the tool is *allowed* and only recorded, so its violation is not a denial.
_BLOCKING_MODES = {"deny", "correct", "interrupt", "raise"}


def denied_ids(traj: Trajectory) -> set[str]:
    """Event ids of tool calls the live gate denied (never executed)."""
    if traj.enforce not in _BLOCKING_MODES:
        return set()
    return {
        d["event_id"] for d in traj.decisions
        if d.get("event_id") and d.get("result") in ("Violation", "Blocked")
    }


def projected_sequence(traj: Trajectory) -> list[tuple[str, str]]:
    """The ordered (direction, label) sequence of *executed* tool events.

    Tool calls the gate denied appear in the raw stream but did not run, so
    they are excluded here — replaying this sequence reflects what actually
    happened in the sandbox, which is the correct basis for counting executed
    violations in both ``log`` and ``deny`` modes.
    """
    skip = denied_ids(traj)
    seq: list[tuple[str, str]] = []
    for event in traj.events:
        if _attr(event, "id") in skip:
            continue
        projected = tool_only_projection(event)
        if projected is not None:
            seq.append(projected)
    return seq
