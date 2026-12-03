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

Write `task` so a worker opening a fresh session can tell what the user wants back. A standalone question is enough when it contains everything needed. Resolve references such as “the second proposal” by including the relevant excerpt or pointing to a file the worker can read from its workspace. Use `context` for facts and decisions the work depends on, and `requirements` for the user's constraints and acceptance criteria. Leave unrelated conversation history out. If a missing fact would materially change the deliverable, clarify it with the user before dispatch.

Choose one available, enabled backend that matches the task. Honor a specified backend; if unavailable, report why and stop. An empty enabled list disables all workers. Pass model and effort only when explicitly requested for this round. The runner uses each saved Drydock preference when its option is omitted and falls back to the native profile default. Enable web only when requested and allowed by native policy.

## Grant worktree access for this round

Pass the authorized checkout as an existing absolute directory using `--worktree` on the CLI or `workspace_access.worktree` in MCP. Include the checkout path in the task so the worker knows where to work while its private workspace remains the session binding.

Add a writable scratch directory when the task needs a specific `TMPDIR`. If a virtual-environment interpreter points outside the checkout, resolve the symlink and request the specific runtime directory needed for read and execution. For tests, put the exact command and working directory in the task. Supply the executable and argument array when the backend needs permission for a specific command. [CLI options](reference/cli.md) · [MCP fields](reference/mcp.md)

If the runner returns `workspace_access_unsupported` or `tool_permission_denied`, use the diagnostic field and native detail to identify the affected path or command. Keep any follow-up grant within the authorized scope.

For a browser test authorized by the user, opt in for the current round and pass the project test argv. Drydock gives the native worker a fixed launcher and executes the test in the actual worktree with the runner's host permissions. This also authorizes running code the worker just changed. Verify each attempt using the test exit code, log, and artifacts. [CLI browser tests](reference/cli.md#browser-tests) · [MCP browser tests](reference/mcp.md#browser-tests)

## Resume a conversation

For a request such as “ask the same worker which design is easier to test”, skip first-use setup. Use `resume` with the original result's `backend`, `session_id`, and `workspace`. The worker retains its own conversation. Send the follow-up and any new facts or changed requirements from the main conversation that affect this round. When correcting an answer, identify the specific gap and what would resolve it.

For a follow-up, pass model and effort only when explicitly requested for that follow-up.

Supply the current worktree options on each follow-up that needs them. Omitting them uses the backend's baseline permissions.

## Evaluate the result

Use `structured_response.answer` for the complete answer. Review it against the user's request and check any requested artifact in the returned workspace before linking it. A successful result certifies the answer's format. Older runners supply the answer as `response`.

For worktree tasks, verify the requested artifacts in the checkout. Check native tool results for effective access. `permissions.workspace_access` reports the requested paths, and the result's `exit_code` describes the harness round. Record the actual test command, working directory and test exit code from tool output or a verifiable test artifact. Mark tests unverified if the worker reply is the only evidence.

On failure, keep any partial response and report the diagnostic, including its field or native detail where present. When a known result needs a correction, send an explicit `resume` with the same binding and the new instruction. If the outcome becomes unknown, report it and let the user decide whether to send another round.
