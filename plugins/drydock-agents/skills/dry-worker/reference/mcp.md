# Dispatch through MCP

## Select workers for a new conversation

Inspect the tools the server publishes. If it offers `get_worker_selection` and `configure_workers`, call the read-only `get_worker_selection`. Use `list_backends` for versions and availability diagnostics. Older servers publish just `list_backends`, `start`, and `resume`; use their `list_backends` directly.

- For a disk selection or process environment override, use the effective list. An explicit empty list disables all workers.
- For `selection_source=unset`, call the foreground `configure_workers` once. The host presents the form and carries the user's answer back on the original call. Let the user make the choice. Wait for `status=configured` and use its effective `enabled_backends`.
- On decline or cancellation, stop this round, including CLI fallback. For other unsuccessful outcomes, report the diagnostic and remedy. If the host cannot present or complete the form, direct the user to run `dry-worker init` in their terminal.

## Start or resume

For a new round, call `start` with `backend` and `task`. For a follow-up, call `resume` with the previous result's `backend`, `session_id`, and `workspace`, plus just the new question as `task`. Resume skips first-use configuration.

When the tool schema advertises `context` and `requirements`, use those optional fields for relevant background and an ordered array of requirements for this round. With older tool schemas, include that information in `task`.

When the schema advertises `workspace_access`, use it for authorized access to existing absolute directories during this round. For example, a `start` request can carry:

```json
{
  "backend": "agy",
  "task": "Run .venv/bin/python -m pytest from /projects/service and report the test exit code.",
  "workspace_access": {
    "worktree": "/projects/service",
    "temp_dir": "/scratch/service-tests",
    "runtime_dirs": ["/opt/python/3.12"],
    "test_argv": [".venv/bin/python", "-m", "pytest"]
  }
}
```

On resume, retain the original private workspace binding and submit the access required for the new round. Read the native tool evidence to confirm permissions and tests.

When Tasks capability is unknown, try the requested operation once. A returned handle means the round was accepted. Follow that handle using the host's Tasks support through completion, failure, or cancellation. Read the worker's answer, declared artifact paths, and native binding from the terminal result. `structured_response` contains `answer` and `artifacts` on success. The legacy `response` field carries the answer or any available raw or partial text on failure. Review `error.category`, `error.code`, `error.field`, `error.detail`, and `error.remedy` when present.

Once the worker enters preparation, `tasks/get` includes a `statusMessage` such as `Backend: Codex` in each `working` response. In Claude Code, open `/tasks` and select the running task to see the backend in its status line. The final result includes the backend identifier and the native binding for resume. [Claude Code MCP task status](https://code.claude.com/docs/en/mcp#report-status-results-and-questions)

Error `-32021` means the request was refused before launch. If the user permits CLI fallback, carry the same request to the [background CLI](cli.md). For MCP-only work, report the refusal. If the connection is lost after acceptance, report the unknown outcome and let the user decide whether to send another round.

## Browser tests

When the user authorizes a browser test and the tool advertises `browser`, send the project's argv array and real worktree. The stdio server inherits the host application's permissions and environment. It needs access to the checkout, dependencies, browser and test URL. Launching the server from a desktop host can give it a different PATH or permission set than an interactive shell. [Host prerequisites and CLI example](cli.md#browser-tests)

Call `start` with:

```json
{
  "backend": "codex",
  "task": "Fix the login test and verify it.",
  "browser": true,
  "workspace_access": {
    "worktree": "/projects/service",
    "test_argv": ["pnpm", "run", "test:e2e"]
  }
}
```

For `resume`, add the exact `session_id` and `workspace` from the prior result, retain its `backend`, and send the new task and current round's browser options. Follow the Tasks handle to its terminal result. Check `structuredContent.status` and `error` for the dispatch outcome, then inspect `browser_test.attempts` for test exit codes, logs and traces. A cancelled task can retain local artifacts from its completed attempts. Browser policy and runtime diagnostics apply equally to CLI and MCP.

A test terminated by a signal uses `128 + signal` in the launcher and in attempt JSON. An attempt interrupted by round cancellation or timeout can have a null exit code.
