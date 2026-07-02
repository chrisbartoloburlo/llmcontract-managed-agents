# llmcontract on Claude Managed Agents

A case study applying [`llmcontract`](https://github.com/chrisbartoloburlo/llmcontract)'s
session-type runtime monitor to the **hosted agent↔tool** layer — an LLM agent
running inside [Claude Managed Agents](https://platform.claude.com/docs/en/managed-agents/overview),
Anthropic's cloud-hosted agent platform.

Companion to:
- [`llmcontract-playwright-mcp`](https://github.com/chrisbartoloburlo/llmcontract-playwright-mcp)
  — the *local* agent↔tool layer (in-process loop, MCP over stdio).
- [`llmcontract-tau2`](https://github.com/chrisbartoloburlo/llmcontract-tau2)
  — the *user↔agent* layer (noisy projection over natural language).

## Why this one is different: gate, not just detect

The other two studies **detect** violations — the loop runs in your process, so
by the time you classify a tool call it has already executed; the monitor
records it. Managed Agents changes the enforcement point.

The agent loop runs on Anthropic's servers and is exposed only as a REST/SSE
**event stream**. Crucially, a toolset configured with
`permission_policy: always_ask` makes the session *pause before a tool runs*,
emitting `session.status_idle` with `stop_reason.type: "requires_action"`. The
client replies with a `user.tool_confirmation` (`allow` / `deny`). So the
contract decision happens **before execution** — `llmcontract` becomes a
*gate*.

That gate is powered by a non-destructive check added to the core library,
`Monitor.peek_receive` / `peek_send`: test whether a tool call is legal
*without* advancing or halting the monitor, then `allow` + commit, or `deny`
and leave the monitor live so the agent can retry a permitted action. The glue
lives in `llmcontract.integration.ManagedAgentsMonitor`.

## The question

> When the agent loop is remote and the only interface is an event stream, does
> session-type enforcement degrade from prevention to detection?

Answer here: **no** — with `always_ask` it stays prevention. So the headline
this repo produces is not just a violation *rate* (like the local studies) but
a **block rate**: how often the gate had to deny a tool call, and whether the
agent recovered — directly comparable to the same-shaped invariant measured
under detection in `-playwright-mcp`.

## Layout

```
protocols/     session-type protocols (read_before_write.py, …)
tasks/         one prompt per file — the task suite
src/generate.py   drive a Managed Agents session + gate live, log the stream
src/extract.py    project a recorded stream into its tool-event sequence
src/replay.py     re-check a trajectory offline; detected vs gated violations
src/sweep.py      aggregate across models/tasks/enforcement modes
src/cost.py       session-runtime + token spend
reports/          findings
trajectories/     generated JSONL (git-ignored)
```

## Usage

```bash
pip install -e ../llmcontract          # the monitor + adapter
pip install anthropic
export ANTHROPIC_API_KEY=...           # or a .env file

# generate one gated trajectory
python3 -m src.generate \
    --task tasks/001_refactor_helper.txt \
    --protocol read_before_write \
    --model claude-opus-4-8 \
    --enforce deny \
    --out trajectories/spike

# analyse (no network / cost)
python3 -m src.replay trajectories/spike/*.jsonl
python3 -m src.sweep  trajectories/spike
python3 -m src.cost   trajectories/spike
```

`--enforce` picks the reaction to a contract-violating tool call:
`deny` (block, let the agent retry), `correct` (deny + inject guidance),
`interrupt` (stop the session), `raise` (fail-closed), `log` (observe only —
reproduces the *detection* baseline for comparison).

## Status

✅ **Transport verified against the live beta (2026-07-02, `anthropic` 0.98.1).**
`smoke_test.py` exercised the full path end-to-end: agent/environment/session
creation, the SSE event stream, `always_ask` → `requires_action` gating, and
`user.tool_confirmation` allow **and** deny. Confirmed live:

- the gate **denies** a protocol-violating tool call before it executes
  (`ToolUse:write` at `PreRead` → denied, monitor left un-halted for retry);
- `generate.py` → `replay.py` runs on real recorded trajectories
  (`enforce=log` detects the write-before-read violation).

Two fixes fell out of the smoke test and are now in place: the adapter treats
any non-`requires_action` idle (the live terminal is `stop_reason.type ==
"end_turn"`, not `"end"`) as end-of-turn; and this study passes
`tool_only_projection` so user/agent *messages* don't enter the tool-only
protocol.

Still **to do** before citing `reports/`: run the full task suite across
models and both enforcement modes (`log` vs `deny`). `smoke_test.py --probe`
dumps the raw event schema if you want to extend the projection.

Note: `generate.py` currently leaves its session idle (no runtime billing once
idle) but does not delete the agent/environment/session — add cleanup before a
large sweep.
```
