# Dispatch through MCP

This manual covers the `dry-worker` MCP tools, their arguments, and their results. For the workflow and when to use each option, see [SKILL.md](../SKILL.md).

## Select workers for a new conversation

Call the read-only `get_worker_selection`. Use `list_backends` for harness versions, availability diagnostics, and `feature_support` such as `browser` and `workspace_access`.

- **Disk selection or process environment override:** use the effective list. An explicit empty list disables all workers.
- **`selection_source=unset`:** call the foreground `configure_workers` once. The host shows a form and returns the user's choice on the same call. Let the user choose. Wait for `status=configured` and use its effective `enabled_backends`.
- **Decline or cancellation:** stop this round, including any CLI fallback.
- **Other unsuccessful outcomes:** report the diagnostic and remedy. If the host cannot show or complete the form, ask the user to run `dry-worker init` in their terminal.

## Round options

`start` and `resume` accept the same round options:

| Option | Argument |
| --- | --- |
| Model, effort | `model`, `effort` |
| Timeout | `timeout_s`: 900 by default, in 300-second steps |
| Checkout | `workspace_access.worktree` |
| Scratch directory | `workspace_access.temp_dir` |
| Runtime directory | `workspace_access.runtime_dirs`: an array |
| Exact command | `workspace_access.test_argv`: the executable followed by its arguments |
| Web access | `web`. See [Web access](#web-access) |
| Browser test | `browser`. See [Browser tests](#browser-tests) |

Every directory must be an existing absolute path. Create scratch directories before dispatch. To grant an interpreter that a virtual environment links to, resolve the link and pass only the directory it points into.

## Start or resume

For a new round, call `start` with `backend`, `task`, and any `context`, `requirements`, and round options:

```json
{
  "backend": "agy",
  "task": "Run .venv/bin/python -m pytest from /projects/service and report the test exit code.",
  "requirements": ["Report the exact command and its exit code"],
  "workspace_access": {
    "worktree": "/projects/service",
    "temp_dir": "/scratch/service-tests",
    "runtime_dirs": ["/opt/python/3.12"],
    "test_argv": [".venv/bin/python", "-m", "pytest"]
  }
}
```

For a follow-up, call `resume` with the previous result's `backend`, `session_id`, and `workspace`, the new question as `task`, and this round's options. `workspace` is the session binding, not an access grant.

## Follow the task

When Tasks support is unknown, try the call once. A returned handle means the round was accepted. Follow it through the host's Tasks support until completion, failure, or cancellation.

- **Progress:** once the worker enters preparation, each `working` response from `tasks/get` carries a `statusMessage` such as `Backend: Codex`. In Claude Code, open `/tasks` and select the running task to see it. [Claude Code MCP task status](https://code.claude.com/docs/en/mcp#report-status-results-and-questions)
- **Error `-32021`:** the request was refused before launch. This is the only error that permits CLI fallback. If the user allows it, send the same request through the [background CLI](cli.md). Otherwise, report the refusal.
- **Lost connection after acceptance:** report the unknown outcome and let the user decide whether to send another round.

## Read the result

Check `structuredContent.status` and `error` in the terminal result for the outcome.

- **Answer:** `structured_response.answer` holds the complete answer, and `structured_response.artifacts` lists the paths the worker declared.
- **Binding:** `backend`, `session_id`, and `workspace` are the values to pass to `resume`. Artifacts are in `workspace`, or in the checkout for worktree tasks.
- **Access:** `permissions.workspace_access` echoes the requested paths. It does not confirm what the native harness enforced. A path or command the harness refused appears in `warnings` when the harness reports it.
- **Exit code:** the top-level `exit_code` describes the native harness round, not any test the worker ran. The result does not record the commands the worker ran or their exit codes. A test's exit code is available only where the worker states it in the answer or in a test artifact it listed.
- **Errors:** read `error.category`, `error.code`, `error.field`, `error.detail`, and `error.remedy` when present, plus any raw or partial text in `response`. Codes mean the same as on the CLI: [Errors](cli.md#errors).
- **Warnings:** read `warnings` even when the round completed. Each entry has `code`, `message`, `detail`, and `remedy`. Codes mean the same as on the CLI: [Errors](cli.md#errors).
- **Usage:** `usage` passes through the native harness's own numbers. On a Codex `resume` it is the running total for the session, so do not add rounds together.

## Web access

When to use it: [Optional features](../SKILL.md#optional-features). Send `web: true` in the `start` or `resume` arguments for the round that needs it:

```json
{
  "backend": "claude",
  "task": "Summarize the changes in the latest release notes of the project.",
  "web": true
}
```

`web` changes only the worker's tools. The native harness policy still decides which requests are allowed. The terminal result's `web` and `permissions.web` fields report the setting for the round. The result does not record whether a fetch or search actually ran. When that matters, ask the worker to cite its sources in the answer.

## Browser tests

When to use it: [Optional features](../SKILL.md#optional-features). Before dispatch, check that the tool schema advertises `browser` and that `list_backends` reports `feature_support.browser` as true for the backend.

Send `browser: true` together with `workspace_access.worktree` and the project's real `workspace_access.test_argv`. A request with `browser` but without either one is rejected before launch. The runner appends the launcher command to the task, so the task only needs to say what to fix or verify:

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

The stdio server inherits the host application's permissions and environment. It needs access to the checkout, dependencies, browser, and test URL. A server launched from a desktop host can have a different PATH or permission set than an interactive shell. [Host prerequisites](cli.md#browser-tests)

On `resume`, send the same browser options again for the new round. Read `browser_test.attempts` for each attempt's exit code, log, and traces. A cancelled task can keep local artifacts from its completed attempts. Exit codes and failure diagnostics are the same as on the CLI: [Browser test results](cli.md#browser-test-results).

## Older servers

- A server without `get_worker_selection` and `configure_workers` publishes only `list_backends`, `start`, and `resume`. Use its `list_backends` directly.
- A tool schema without `context` and `requirements` takes that information inside `task`.
- A tool schema without `workspace_access` or `browser` does not support those options.
- `response` alone carries the answer when `structured_response` is absent.
