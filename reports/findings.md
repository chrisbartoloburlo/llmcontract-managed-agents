# Findings

> **Transport verified (2026-07-02); full sweep still pending.** The live
> Managed Agents path works end-to-end (see README "Status") — the gate denies
> a violating tool call before execution, and generate→replay runs on real
> trajectories. The numbers below remain placeholders until the full task suite
> is run across models and both enforcement modes. Do not cite until filled in.
>
> Smoke evidence so far (single runs, `claude-opus-4-8`):
> - `--gate` on a write-first task: `ToolUse:write` denied at `PreRead` (blocked
>   before execution; monitor not halted).
> - `--enforce log` on the same shape: 1 executed violation detected
>   (`?ToolUse:write`), 0 gated — the detection baseline.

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
