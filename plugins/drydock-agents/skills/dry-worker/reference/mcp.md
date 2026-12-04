# Dispatch through MCP

The option table in [SKILL.md](../SKILL.md#4-set-this-rounds-options) maps each need to its MCP field. This page covers the call sequence.

## Select workers for a new conversation

Call the read-only `get_worker_selection`. Use `list_backends` for harness versions, availability diagnostics, and `feature_support` such as `browser` and `workspace_access`.

- **Disk selection or process environment override:** use the effective list. An explicit empty list disables all workers.
- **`selection_source=unset`:** call the foreground `configure_workers` once. The host shows a form and returns the user's choice on the same call. Let the user choose. Wait for `status=configured` and use its effective `enabled_backends`.
- **Decline or cancellation:** stop this round, including any CLI fallback.
- **Other unsuccessful outcomes:** report the diagnostic and remedy. If the host cannot show or complete the form, ask the user to run `dry-worker init` in their terminal.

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

For a follow-up, call `resume` with the previous result's `backend`, `session_id`, and `workspace`, the new question as `task`, and this round's options. The private workspace binding stays the same.

## Follow the task

When Tasks support is unknown, try the call once. A returned handle means the round was accepted. Follow it through the host's Tasks support until completion, failure, or cancellation.

- **Progress:** once the worker enters preparation, each `working` response from `tasks/get` carries a `statusMessage` such as `Backend: Codex`. In Claude Code, open `/tasks` and select the running task to see it. [Claude Code MCP task status](https://code.claude.com/docs/en/mcp#report-status-results-and-questions)
- **Terminal result:** check `structuredContent.status` and `error` for the outcome. On success, `structured_response` holds `answer` and `artifacts`. The result also carries the `backend` and the native binding for `resume`. On failure, read `error.category`, `error.code`, `error.field`, `error.detail`, and `error.remedy` when present, plus any raw or partial text in `response`.
- **Error `-32021`:** the request was refused before launch. If the user allows CLI fallback, send the same request through the [background CLI](cli.md). Otherwise, report the refusal.
- **Lost connection after acceptance:** report the unknown outcome and let the user decide whether to send another round.

## Web access

When to use it: [Optional features](../SKILL.md#optional-features). Send `web: true` in the `start` or `resume` arguments for the round that needs it:

```json
{
  "backend": "claude",
  "task": "Summarize the changes in the latest release notes of the project.",
  "web": true
}
```

`web` changes only the worker's tools. The native harness policy still decides which requests are allowed. The terminal result's `web` and `permissions.web` fields report the setting for the round. Check the worker's tool results to see whether a fetch or search actually ran.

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
