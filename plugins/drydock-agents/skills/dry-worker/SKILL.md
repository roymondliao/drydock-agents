---
name: dry-worker
description: Delegates a task to a dry-mode worker, a fresh Claude Code, Codex, or agy (Antigravity) session started through Drydock with minimal custom context and tools, and resumes that worker for follow-ups. Use when the user asks to delegate through Drydock or dry-worker, send work to Codex, Claude Code, or agy as a separate worker, get an independent second opinion, or ask the same worker a follow-up question. Inside a worker, do not use this skill; complete the assigned task directly.
---

# Delegate a task with Drydock

Run this workflow from the main agent. For a follow-up to an existing worker, go to [Resume a worker](#resume-a-worker).

## 1. Choose the dispatch path

- **MCP:** use it when the `dry-worker` MCP tools are available. Read the [MCP reference](reference/mcp.md) before the first call.
- **Background CLI:** use it when the MCP tools are not available, or as an authorized fallback. Read the [CLI reference](reference/cli.md) before the first call.

When MCP Tasks support is unknown, try the MCP call once. Only error `-32021`, a refusal before launch, permits switching to the CLI, and only when the user allows the fallback.

## 2. Choose the backend

Pick one backend that is enabled, available, and suited to the task. Honor a backend the user names. If it is unavailable, report the reason and stop. An empty enabled list means the user has disabled all workers. Each reference shows how to read the list and how to run first-use selection.

## 3. Write the request

The worker starts a fresh session and sees nothing from this conversation.

- **`task`:** what the user wants back. A standalone question is enough when it is self-contained. Resolve references such as "the second proposal" by quoting the excerpt or naming a file the worker can read.
- **`context`:** facts and decisions the work depends on.
- **`requirements`:** the user's constraints and acceptance criteria, in order.

Leave out unrelated history. If a missing fact would materially change the deliverable, ask the user before dispatch.

## 4. Set this round's options

Options apply only to the round that carries them, both on `start` and on `resume`. When an option is omitted, the runner uses the saved Drydock preference, then the native profile default. Pass each option only when the user asks for it or the task needs it.

| Need | CLI | MCP |
| --- | --- | --- |
| Model or effort the user asked for | `--model`, `--effort` | `model`, `effort` |
| Longer round (900 s default, 300 s steps) | `--timeout-s` | `timeout_s` |
| Work in an authorized checkout | `--worktree` | `workspace_access.worktree` |
| Writable scratch space as `TMPDIR` | `--temp-dir` | `workspace_access.temp_dir` |
| Read and execute an external runtime | `--runtime-dir` (repeat) | `workspace_access.runtime_dirs` |
| Permit one exact command | `--test-argv-json` | `workspace_access.test_argv` |

All paths must be existing absolute directories. When using a worktree, also name its path in `task`. The worker's private workspace stays its session binding.

- **Runtimes:** if a virtual-environment interpreter links outside the checkout, resolve the link and grant only the runtime directory it needs.
- **Tests:** put the exact command and working directory in `task`. Pass the argv when the backend needs permission for that command.

If the runner returns `workspace_access_unsupported` or `tool_permission_denied`, use the error's `field` and `detail` to find the affected path or command. Keep any new grant within the authorized scope.

### Optional features

Two features open extra capability for one round. Both are off by default. Enable each only when its condition below holds, and enable it again on each `resume` that needs it. They are independent: web access does not affect the browser test, and the browser test does not give the worker web tools.

- **Web access:** gives the worker web tools such as page fetch and search, within the native harness policy. Use it when the user asks for web access, or the task needs current external information and the user allows it. How to enable: [CLI](reference/cli.md#web-access) · [MCP](reference/mcp.md#web-access).
- **Browser test:** Drydock runs the project's own test command in the real worktree with the runner's host permissions. The worker triggers it, fixes code, and runs it again, so this also runs code the worker just changed. Use it only when the user authorizes running the project's browser or end-to-end test as part of the task. How to enable: [CLI](reference/cli.md#browser-tests) · [MCP](reference/mcp.md#browser-tests).

## 5. Dispatch and wait

Run the round through the chosen reference. The MCP path returns a Tasks handle. The CLI path runs as a background process. Continue other work while it runs, and collect the terminal result.

## 6. Evaluate the result

- **Answer:** `structured_response.answer` holds the complete answer, and `structured_response.artifacts` lists the paths the worker declared. Success certifies the format, not the content. Review the answer against the user's request.
- **Artifacts:** check each requested artifact in the returned workspace, or in the checkout for worktree tasks, before linking it.
- **Access and tests:** native tool results show the access that took effect. `permissions.workspace_access` echoes the request, and `exit_code` describes the harness round. Record the actual test command, working directory, and test exit code from tool output or a test artifact. If the worker's reply is the only evidence, mark the tests unverified.
- **Failure:** keep any partial response. Report `error.code` with its `field`, `detail`, and `remedy` when present.
- **Unknown outcome:** if observation was interrupted, report that the outcome is unknown and let the user decide whether to send another round.

## Resume a worker

For a request such as "ask the same worker which design is easier to test", use the same dispatch path and skip backend selection and first-use setup. Call `resume` with the original result's `backend`, `session_id`, and `workspace`. The worker keeps its own conversation, so send only:

- the follow-up question;
- new facts or changed requirements from this conversation that affect the round;
- this round's options and optional features from step 4. Omitted worktree options fall back to the backend's baseline permissions.

When correcting an answer, name the specific gap and what would resolve it.
