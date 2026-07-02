# Findings

> **No live runs yet.** This file is the report template; the numbers below are
> placeholders until `src/generate.py` has been smoke-tested against the live
> Managed Agents beta (see the repo README "Status" section). Do not cite until
> filled in from real trajectories.

## Setup

- **Protocol:** `read_before_write` — no `write`/`edit` tool call before the
  first `read` (the hosted analogue of `-playwright-mcp`'s
  `snapshot_before_interact`).
- **Models:** _tbd_ (e.g. claude-opus-4-8, claude-sonnet-4-6, claude-haiku-4-5)
- **Tasks:** `tasks/` (N = _tbd_)
- **Enforcement modes:** `deny` (gate), `log` (detection baseline).

## Headline (to fill in)

| model | enforce | runs | violated | gated denials | tools |
|-------|---------|------|----------|---------------|-------|
| …     | log     | …    | …        | 0             | …     |
| …     | deny    | …    | 0        | …             | …     |

The comparison that matters:

- **`log` mode** reproduces the *detection* baseline (violations execute, then
  get recorded) — directly comparable to the local `-playwright-mcp` numbers.
- **`deny` mode** should show **zero executed violations** and a nonzero
  **gated-denial** count: the same illegal tool calls, caught before execution.

The delta between "violations detected under `log`" and "denials gated under
`deny`" is the empirical statement that on Managed Agents the contract is a
gate, not just a monitor.

## Open questions

- Do agents **recover** after a denial, or retry the same illegal call / give
  up? (`deny` vs `correct` should differ here.)
- Does the block rate scale with model capability the way violation rate does
  in the local studies?
