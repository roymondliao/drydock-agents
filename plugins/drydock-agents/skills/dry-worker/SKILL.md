---
name: dry-worker
description: Delegates tasks to workers running through local native agent harnesses (Claude Code, Codex, or agy). Each worker approximates dry mode by limiting custom context and tools where its harness supports it. Use when the user asks to delegate through Drydock, send a task to a dry-mode worker, or ask the same worker a follow-up.
---

# Delegate a task with Drydock

Run this workflow from the main agent. For a follow-up to an existing worker, go directly to **Resume a conversation**. Inside a worker, complete the assigned task directly.

## Choose the dispatch path

- **MCP configured:** Read the [MCP reference](reference/mcp.md) for discovery, first-use worker selection, and background Tasks. When Tasks support is unknown, try the requested MCP operation once. Follow any returned handle. Only a pre-launch refusal with `-32021` permits switching to the background CLI, and only when fallback is authorized.
- **CLI dispatch:** Read the [CLI reference](reference/cli.md) for background execution, UTF-8 stdin, result collection, and exit diagnostics.

## Start a conversation

Choose one available, enabled backend that matches the task. Honor a specified backend; if unavailable, report why and stop. An empty enabled list disables all workers. Pass the task text and only the requested options. Leave model and effort unset to use profile defaults. Enable web only when requested and allowed by native policy.

## Resume a conversation

For a request such as “ask the same worker which design is easier to test”, skip first-use setup. Send only the follow-up question and the original result's `backend`, `session_id`, and `workspace` using the chosen transport's `resume` operation.

Return the complete worker response and link requested artifacts from its workspace. Keep the native binding for follow-ups. If the outcome becomes unknown, report it and let the user decide whether to send another round.
