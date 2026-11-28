---
name: dry-worker
description: Dispatch work to Claude Code, Codex, or agy, collect the full answer, and continue the same worker conversation. Use when the user asks to delegate a task to another local harness.
---

# Dispatch a dry worker

1. Discover which workers can run with MCP `list_backends` or `dry-worker backends --json`. Choose an available backend that matches the request. Do not run this skill inside the worker.
2. Send just the user's task text and the required options. Keep web off unless requested. Leave model and effort unset unless specified for that round.
3. If dry-worker MCP is configured and Tasks support is either confirmed or unknown, try the original operation (`start` or `resume`) once. Keep the returned task handle and follow it to its terminal tool result. A handle means the worker was accepted. If the host returns `-32021`, the worker did not start. Use the background CLI only if fallback is permitted. When dry-worker MCP is not configured, use the background CLI directly.
4. For CLI, pass the task as UTF-8 stdin and use `dry-worker start --backend <backend> --json`. Let the host monitor this background command's stdout, stderr and exit status. Keep the complete answer and the `backend`, `session_id` and `workspace` from the structured result.
5. For a follow-up, send only the new message. Pass the three binding fields together to the MCP `resume` tool, or use `dry-worker resume --backend <backend> --session-id <session_id> --workspace <workspace> --json` with the message on stdin. Do not dispatch the same round twice.

Report actionable diagnostics when a worker cannot complete the task. If a runner disconnects before delivery, treat the outcome as unknown and let the user decide whether to send another message. Report the worker's complete response and link any requested artifacts in its workspace.

Codex worker dry runs suppress plugin and skill instructions, project documentation, custom MCP and hooks through native options. The installed Codex version can still load user-level `AGENTS.md`. The result reports `permissions.context_filter=partial` and this remaining source.

agy applies native, per-turn URL and MCP permissions. Its built-in `search_web` can still run with web off, and native rules, hooks, skills, and plugin context may still load. If the task requires web search to be disabled, choose a backend that can enforce that constraint.
