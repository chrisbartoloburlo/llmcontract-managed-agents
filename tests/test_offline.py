"""Offline pipeline tests: extract → replay over recorded fixtures.

These need no network or API key — they replay hand-written trajectory logs
that mimic `generate.py` output, covering the two enforcement regimes:

* ``log``  — the violating tool call *executed* → replay detects it.
* ``deny`` — the violating tool call was *gated* (denied) before execution →
  it is excluded from the executed sequence, so replay finds zero executed
  violations and reports the denial instead.
"""

from pathlib import Path

from src.extract import load_trajectory, projected_sequence, denied_ids
from src.replay import replay

FIX = Path(__file__).parent / "fixtures"


def test_log_mode_detects_executed_violation():
    traj = load_trajectory(FIX / "log_violation.jsonl")
    assert traj.enforce == "log"
    # Nothing was gated; the write executed and appears in the sequence.
    assert denied_ids(traj) == set()
    assert ("receive", "ToolUse:write") in projected_sequence(traj)

    r = replay(traj)
    assert r.detected_violations == 1
    assert r.first_violation == "?ToolUse:write"
    assert r.gated_denials == 0


def test_deny_mode_gates_violation_and_agent_recovers():
    traj = load_trajectory(FIX / "deny_gated.jsonl")
    assert traj.enforce == "deny"
    # The first (illegal) write was denied → excluded from executed sequence.
    assert denied_ids(traj) == {"t1"}
    seq = projected_sequence(traj)
    assert ("receive", "ToolUse:read") in seq
    # Only the *legal* post-read write survives; the denied one is gone.
    assert seq == [
        ("receive", "ToolUse:read"),
        ("receive", "ToolResult"),
        ("receive", "ToolUse:write"),
        ("receive", "ToolResult"),
    ]

    r = replay(traj)
    assert r.detected_violations == 0   # nothing illegal actually executed
    assert r.gated_denials == 1         # the block happened at the gate
