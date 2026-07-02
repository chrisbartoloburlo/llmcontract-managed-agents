"""Estimate the spend of a trajectory batch.

Managed Agents bills two ways (beta rates, July 2026 — verify before quoting):
  * standard token pricing per model, and
  * **session runtime** at ~$0.08 per session-hour, accrued while running.

This reads recorded events for token usage (``span.model_request_end`` /
``usage`` fields) and the meta/summary timestamps for wall-clock session time,
and reports a per-run and total estimate. Rates live in ``RUNTIME_PER_HOUR``
and ``TOKEN_RATES`` — update them from the live pricing page.

    python3 -m src.cost trajectories/spike
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from src.extract import load_trajectory
from src.sweep import _iter_trajectories

RUNTIME_PER_HOUR = 0.08  # USD per session-hour (beta)

# USD per million tokens, per model. Fill in from the live pricing page.
TOKEN_RATES: dict[str, dict[str, float]] = {
    # "claude-opus-4-8": {"input": 5.0, "output": 25.0},
}


def _parse_ts(ts: str) -> float | None:
    try:
        return time.mktime(time.strptime(ts, "%Y-%m-%dT%H:%M:%SZ"))
    except (ValueError, TypeError):
        return None


def _usage_tokens(events: tuple[dict, ...]) -> tuple[int, int]:
    """Sum (input, output) tokens across recorded model-request spans/usage."""
    inp = out = 0
    for e in events:
        usage = e.get("usage") if isinstance(e, dict) else None
        if isinstance(usage, dict):
            inp += int(usage.get("input_tokens", 0) or 0)
            out += int(usage.get("output_tokens", 0) or 0)
    return inp, out


def main(argv: list[str]) -> int:
    roots = [Path(a) for a in argv[1:]] or [Path("trajectories")]
    files = list(_iter_trajectories(roots))
    if not files:
        print("no trajectories found", file=sys.stderr)
        return 1

    total = 0.0
    print(f"{'run':40s} {'sess_s':>7s} {'in_tok':>8s} {'out_tok':>8s} {'usd':>8s}")
    print("-" * 80)
    for f in files:
        t = load_trajectory(f)
        start = _parse_ts(t.summary.get("started_at") or "") or 0
        # meta holds started_at; summary holds ended_at
        meta_start = None
        end = _parse_ts(t.summary.get("ended_at") or "")
        seconds = (end - start) if (start and end) else 0.0
        inp, out = _usage_tokens(t.events)

        runtime_usd = RUNTIME_PER_HOUR * (seconds / 3600.0)
        rates = TOKEN_RATES.get(t.model, {})
        token_usd = (inp / 1e6) * rates.get("input", 0.0) + (out / 1e6) * rates.get("output", 0.0)
        usd = runtime_usd + token_usd
        total += usd
        print(f"{f.stem[:40]:40s} {seconds:7.0f} {inp:8d} {out:8d} {usd:8.4f}")

    print("-" * 80)
    print(f"{'TOTAL':40s} {'':7s} {'':8s} {'':8s} {total:8.4f}")
    if not TOKEN_RATES:
        print("\nNOTE: TOKEN_RATES is empty — only session-runtime cost counted. "
              "Fill in per-model rates in src/cost.py for full estimates.",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
