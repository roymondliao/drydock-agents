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

Read the terminal result’s `structuredContent`. For a round, check its `status` and `error`.

### Result schema

A validation or runner error can return an object containing only `error`. When the runner returns a round result, `structuredContent` has this shape:

```text
{
  "status": "completed" | "failed" | "timed_out",
  "response": { "answer": string, "artifacts": string[] } | null,
  "error": Error | null,
  "warnings": Diagnostic[],
  "browser_test"?: BrowserTest,
  "backend": string,
  "session_id": string | null,
  "workspace": string | null,
  "request": {
    "model": string | null,
    "effort": string,
    "timeout_s": integer,
    "permissions": object | null
  },
  "metadata": {
    "host": "cli" | "mcp",
    "executable": string,
    "version": string | null,
    "config_dir": string | null,
    "model": string | null,
    "elapsed_s": number | null,
    "exit_code": integer | null,
    "exit_signal": integer | null,
    "usage": { "round": Counts | null, "session": Counts | null } | null
  }
}

Counts = { "input_tokens": integer, "cached_input_tokens": integer, "output_tokens": integer, "cost_usd"?: number }

Diagnostic = {
  "code": string,
  "severity": "error" | "warning",
  "message": string,
  "remedy": string,
  "detail": string | null,
  "backend": string | null,
  "field": string | null,
  "value": string | integer | boolean | null,
  "model": string | null,
  "supported": string[] | null,
  "host": string | null,
  "layer": string | null,
  "category": "incomplete" | "execution_failed" | null
}

Error = Diagnostic plus { "raw_output": string | null }

BrowserTest = { "status": string, "attempts": Attempt[] }

Attempt = { "number": integer, "status": string, "exit_code": integer | null, "log_path": string | null, "artifacts": string[] }
```

In this notation, `?` marks an optional key. A browser test round includes `browser_test`. A valid Claude session total includes `cost_usd` when a usable cost is available.

### Result fields

The outcome and the reply:

| Field | What it tells you |
| --- | --- |
| `status` | How the round ended: `completed`, `failed`, or `timed_out`. |
| `response` | On a completed round, `answer` holds the format-validated reply and `artifacts` lists paths declared by the worker. Verify each requested file in the workspace or checkout. On a failed or timed-out round, `response` is `null`, including when a browser test failed after a valid reply. |
| `error` | Why the round did not complete. `null` when it completed. |
| `warnings` | Conditions observed during the round. Read them even when the round completed. |
| `browser_test` | The test runs of a browser test round. [Browser test results](cli.md#browser-test-results) |

The session binding:

| Field | What it tells you |
| --- | --- |
| `backend`, `session_id`, `workspace` | The values to pass to `resume` to continue with the same worker. `session_id` is `null` when the native harness returned no usable session. |

`request` is what Drydock asked the native harness for. It does not confirm what the harness enforced.

| Field | What it tells you |
| --- | --- |
| `request.model` | The model asked for: this round's option, or the saved worker preference. `null` leaves the choice to the native harness. |
| `request.effort` | The effort asked for, chosen the same way. `backend_default` leaves the choice to the native harness. |
| `request.timeout_s` | The time limit of the round, in seconds. |
| `request.permissions` | The settings Drydock prepared for the harness. This is `null` if preparation failed before the settings were recorded. `web` is the web setting. `workspace_access` echoes the requested paths. The other keys depend on the backend. A path or command the harness refused appears in `warnings` when the harness reports it. |

`metadata` is how the round ran.

| Field | What it tells you |
| --- | --- |
| `metadata.host` | The entry that ran the round: `cli` or `mcp`. |
| `metadata.executable`, `metadata.version` | The native harness that ran the round, and its version. |
| `metadata.config_dir` | The dedicated profile directory the harness used. |
| `metadata.model` | The model the harness reported for the round. `null` when it reported none. |
| `metadata.elapsed_s` | How long the round took, in seconds. |
| `metadata.exit_code`, `metadata.exit_signal` | How the native harness process ended. For a runner-managed browser test, read `browser_test.attempts[].exit_code`. For worker-run tests, consult the answer or a declared test artifact. |
| `metadata.usage` | Token counts normalized from the harness output. Each scope needs complete integer counts. If neither scope is usable, `usage` is `null`. |

`metadata.usage` has two scopes with the same field names:

| Field | What it tells you |
| --- | --- |
| `round` | The counts of this round. `null` when the harness does not report them. Drydock maps Codex and agy counts to `session` only. The agy scope is inferred from observed sessions. |
| `session` | The running total of the session up to this round. Do not add the `session` of several rounds together. |
| `input_tokens` | All input the model processed, including cached input. |
| `cached_input_tokens` | The part of `input_tokens` that was read from the cache. |
| `output_tokens` | Output tokens reported by the harness. For agy, whether this includes thinking tokens is unverified. |
| `cost_usd` | The cost the harness reported, in US dollars. |

`error` and each entry of `warnings` are diagnostics:

| Field | What it tells you |
| --- | --- |
| `code` | The stable code of the condition. [Errors](cli.md#errors) |
| `severity` | `error` or `warning`. |
| `message`, `remedy` | What was observed, and what the caller can safely do next. |
| `detail` | Additional diagnostic context from the harness or runner, such as a native error message or browser test log path. |
| `field`, `value`, `supported` | The input the diagnostic is about, when there is one: its name, the value it had, and the supported values. |
| `backend`, `model`, `host`, `layer` | Where the condition was observed. |
| `category` | Set only in `error`: `incomplete` or `execution_failed`. |
| `raw_output` | Only in `error`: the raw text of the failed round when there is any, such as an unfinished answer or an answer in the wrong format. It is not a verified answer. `null` when the round left no text, or the text only repeats `detail`. |

Codes mean the same as on the CLI: [Errors](cli.md#errors).

## Web access

When to use it: [Optional features](../SKILL.md#optional-features). Send `web: true` in the `start` or `resume` arguments for the round that needs it:

```json
{
  "backend": "claude",
  "task": "Summarize the changes in the latest release notes of the project.",
  "web": true
}
```

`web` changes only the worker's tools. The native harness policy still decides which requests are allowed. The terminal result's `request.permissions.web` reports the setting for the round. The result does not record whether a fetch or search actually ran. When that matters, ask the worker to cite its sources in the answer.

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

## Report a Drydock issue

Use the foreground tools `report_issue` (create) and `add_issue_update` (append). Both return directly without MCP Tasks negotiation or a task handle, accept top-level named fields (no wrapper object), and work even when no native worker is installed or enabled.

Pass all four questions to `report_issue`:

```json
{
  "what_happened": "Worker reported passing tests, but the result listed no test artifact.",
  "impact": "Could not verify the test claim without re-running.",
  "action_taken": "Recorded the gap before re-running tests on the host.",
  "evidence_location": {
    "backend": "claude",
    "session_id": "7bd743e7-c4a3-425c-9d0d-87cf5f6737a0",
    "reference": "Round 1 answer claimed pytest passed; no artifact path listed."
  }
}
```

When a round failed before obtaining a native session, pass this nested `evidence_location` object inside `report_issue` (explicit `null` for `session_id` with a required `reference`):

```json
{
  "evidence_location": {
    "backend": "codex",
    "session_id": null,
    "reference": "Dispatch failed before session creation; check the error detail."
  }
}
```

Append follow-up findings with `add_issue_update`, supplying the `report_id` returned in `structuredContent.report_id` and at least one updated question. Omit unchanged questions instead of passing `null`:

```json
{
  "report_id": "<report_id from report_issue>",
  "action_taken": "Re-ran the same test outside the worker and it passed, narrowing the issue to the worker environment."
}
```

To append to an MCP-created report from the CLI on the same OS account, set `report_id` from the MCP receipt (either directly or by extracting it from the saved receipt JSON) and pipe the update to `dry-worker report-issue add`:

```sh
report_id="<report_id from report_issue structuredContent>"
python3 -c 'import json, sys; print(json.dumps({"report_id": sys.argv[1], "action_taken": "Re-ran the same test outside the worker and it passed, narrowing the issue to the worker environment."}))' "$report_id" |
  dry-worker report-issue add
```

If `report_issue` fails with `isError: true` and `error.code: "invalid_report"` (for example missing `impact` and `evidence_location.session_id`), fix every listed path in `error.fields` and call `report_issue` again with the complete arguments.

### Report receipts and errors

- **Success:** `isError` is `false` and `structuredContent` holds `{"report_id": "...", "path": "/abs/path/..."}`. `report_id` identifies the local report; `session_id` identifies the worker session in the native harness.
- **Failure:** `isError` is `true` and `structuredContent` holds `{"error": {"code": "...", "message": "...", "fields": [...]}}` with the same codes (`invalid_report`, `report_not_found`, `report_storage_failed`) and field paths as [CLI report errors](cli.md#report-receipts-and-errors). When `invalid_report` returns multiple paths (for example `impact` and `evidence_location.session_id`), fix all of them and resubmit.

Reports are stored under `~/.drydock-agents/bug-reports/YYYY-MM/<report_id>.md` (UTC creation month, owner-only `0700`/`0600`) and kept until the user manually deletes them. Include concise summaries and local evidence clues without pasting credentials; original log lifecycles belong to their sources. If a reply is lost after submission, check the local report before resubmitting to avoid duplicates.

## Older servers

- A server without `report_issue` and `add_issue_update` does not support MCP issue reporting; use the CLI on a runner that includes `report-issue`.
- A server without `get_worker_selection` and `configure_workers` publishes only `list_backends`, `start`, and `resume`. Use its `list_backends` directly.
- A tool schema without `context` and `requirements` takes that information inside `task`.
- A tool schema without `workspace_access` or `browser` does not support those options.
- A round result with `status` and without `request` and `metadata` comes from a server before 0.6.0. On success, its answer is in `structured_response.answer`, or in `response` as text when `structured_response` is absent. Its flat `model` holds the reported model when available, otherwise the requested model. Other settings and execution details are at its top level, and its `usage` is the native harness's own object.
