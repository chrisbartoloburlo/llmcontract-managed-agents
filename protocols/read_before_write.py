"""Managed Agents invariant: read a file before you write or edit one.

This is the *hosted agent↔tool* analogue of `llmcontract-playwright-mcp`'s
`snapshot_before_interact`: a documented-workflow invariant over the agent's
tool calls, encoded as a session type. Where the Playwright study can only
*detect* violations after a trajectory is generated, the Managed Agents
permission-policy flow lets us *gate* the offending tool call before it runs
(see the repo README).

Projection (see `src/extract.py` — the study is scoped to the agent↔tool
layer, so user/agent *messages* are ignored and only tool events are
projected):

- ``ToolUse:read``   — the built-in ``read`` (or MCP read-like) tool
- ``ToolUse:write``  — ``write``
- ``ToolUse:edit``   — ``edit``
- ``ToolUse:bash``   — ``bash`` (a side-effecting escape hatch, always legal)
- ``ToolResult``     — any tool result

Protocol:

    rec PreRead.?{
        ToolUse:read.rec Ready.?{
            ToolUse:read.Ready,
            ToolUse:write.Ready,
            ToolUse:edit.Ready,
            ToolUse:bash.Ready,
            ToolResult.Ready
        },
        ToolUse:bash.PreRead,
        ToolResult.PreRead
    }

Two states. **PreRead** — no file has been read yet, so ``write``/``edit``
are violations; only ``read``, ``bash`` and results are legal. The first
``read`` transitions to **Ready**, after which every tool is permitted.

This is the *minimal, file-agnostic* version: it fires the moment the agent
edits before any read at all. A stricter per-path version (read *this* file
before writing *this* file) would encode the file argument into the label
via a custom projection — future work, mirroring the Playwright study's
minimal-vs-strict note.
"""

PROTOCOL = (
    "rec PreRead.?{"
    "ToolUse:read.rec Ready.?{"
    "ToolUse:read.Ready, ToolUse:write.Ready, ToolUse:edit.Ready,"
    " ToolUse:bash.Ready, ToolResult.Ready"
    "},"
    " ToolUse:bash.PreRead,"
    " ToolResult.PreRead"
    "}"
)
