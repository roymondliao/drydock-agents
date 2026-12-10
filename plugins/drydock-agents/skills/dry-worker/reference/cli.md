# Dispatch through the background CLI

This manual covers the `dry-worker` commands, their options, and their output. For the workflow and when to use each option, see [SKILL.md](../SKILL.md).

## Check the backend

Run `dry-worker backends --json`. Check that the chosen backend is `enabled` and `available`. Read `feature_support` before using workspace access or browser tests. If the profile needs authentication or setup, give the user the `reason` and `remedy`. First-use selection and setup run through the interactive `dry-worker init`, which the user runs in their own terminal.

## Round options

`start` and `resume` accept the same round options:

| Option | Flag |
| --- | --- |
| Model, effort | `--model <name>`, `--effort <level>` |
| Timeout | `--timeout-s <seconds>`: 900 by default, in 300-second steps |
| Checkout | `--worktree <dir>` |
| Scratch directory | `--temp-dir <dir>` |
| Runtime directory | `--runtime-dir <dir>`, repeated once per directory |
| Exact command | `--test-argv-json '<JSON array>'`: the executable followed by its arguments |
| Web access | `--web`. See [Web access](#web-access) |
| Browser test | `--browser`. See [Browser tests](#browser-tests) |

Every directory must be an existing absolute path. Create scratch directories before dispatch. To grant an interpreter that a virtual environment links to, resolve the link and pass only the directory it points into.

## Start a round

Run the command in the host's background execution facility. Write the task to stdin as UTF-8 and close stdin when the message is complete:

```sh
printf '%s' "$task" | dry-worker start --backend "$backend" --json
```

To pass context and requirements, add `--input-format json` and send a JSON object with a required `task`, an optional `context`, and an optional ordered `requirements` array of strings. `--json` controls only the output format. With the default text input, stdin can hold any text, including JSON examples.

```sh
printf '%s' '{"task":"Compare the two designs","context":"Both services run for one week","requirements":["List two compatibility risks"]}' |
  dry-worker start --backend "$backend" --input-format json --json
```

A round with workspace access:

```sh
printf '%s' 'Run .venv/bin/python -m pytest from /projects/service and report the test exit code.' |
  dry-worker start --backend agy --json --worktree /projects/service \
    --temp-dir /scratch/service-tests --runtime-dir /opt/python/3.12 \
    --test-argv-json '[".venv/bin/python","-m","pytest"]'
```

## Resume

Pass the native binding from the previous result and only the follow-up text. Add this round's options separately; `--workspace` is the session binding, not an access grant.

```sh
printf '%s' "$followup" | dry-worker resume --backend "$backend" \
  --session-id "$session_id" --workspace "$workspace" --json
```

## Read the result

Monitor stdout, stderr, and the process exit code.

- **Progress:** in text mode, `start` and `resume` write one line such as `Backend: Claude Code` to stderr when the worker enters preparation. With `--json`, add `--progress` to get that line. Stdout still holds one final JSON object, and diagnostics still go to stderr.
- **Text mode:** without `--json`, stdout carries the complete answer when the round completed. For a failed or timed-out round, stdout carries the status, and stderr carries the diagnostic followed by any text in `error.raw_output`.
- **Interrupted observation:** inspect whatever outcome is available before considering a new dispatch.

### Result schema

With `--json`, a request rejected before a round produces an error-only object with exit code 2. For a round result, `--json` writes this object to stdout:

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
| `browser_test` | The test runs of a browser test round. [Browser test results](#browser-test-results) |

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
| `code` | The stable code of the condition. [Errors](#errors) |
| `severity` | `error` or `warning`. |
| `message`, `remedy` | What was observed, and what the caller can safely do next. |
| `detail` | Additional diagnostic context from the harness or runner, such as a native error message or browser test log path. |
| `field`, `value`, `supported` | The input the diagnostic is about, when there is one: its name, the value it had, and the supported values. |
| `backend`, `model`, `host`, `layer` | Where the condition was observed. |
| `category` | Set only in `error`: `incomplete` or `execution_failed`. |
| `raw_output` | Only in `error`: the raw text of the failed round when there is any, such as an unfinished answer or an answer in the wrong format. It is not a verified answer. `null` when the round left no text, or the text only repeats `detail`. |

### Errors

The fields of a diagnostic are under [Result fields](#result-fields).

- Category `incomplete` covers cases such as an invalid response format or a timeout. Category `execution_failed` marks an execution failure.
- `workspace_access_unsupported` names an access combination the native harness cannot provide.
- `tool_permission_denied` names a path or command the native harness refused. Use `field` and `detail` to find which one.
- `worker_permission_denied` means the native harness ended the round because an action needed approval that it could not ask for. `detail` names the action, its target, and the steps before the round ended. Review the partial work, then resume the session if more work is needed.
- A `sandbox_error` warning means a command may have failed because of the native sandbox rather than the task. `detail` quotes the command and the relevant output. The native harness does not report every such failure, so a round without this warning can still have had one.

## Web access

When to use it: [Optional features](../SKILL.md#optional-features). Add `--web` to `start` or `resume` for the round that needs it:

```sh
printf '%s' 'Summarize the changes in the latest release notes of the project.' |
  dry-worker start --backend "$backend" --web --json
```

`--web` changes only the worker's tools. The native harness policy still decides which requests are allowed. The result's `request.permissions.web` reports the setting for the round. The result does not record whether a fetch or search actually ran. When that matters, ask the worker to cite its sources in the answer.

## Browser tests

When to use it: [Optional features](../SKILL.md#optional-features). Before dispatch, check that `feature_support.browser` is true for the backend in `dry-worker backends --json`.

Add `--browser` together with the existing absolute `--worktree` and the project's real test argv in `--test-argv-json`. A request with `--browser` but without either one is rejected before launch. The runner appends the launcher command to the task, so the task only needs to say what to fix or verify:

```sh
cd /projects/service
printf '%s\n' 'Fix the login test and verify it.' |
  dry-worker start --backend codex --browser --worktree "$PWD" \
    --test-argv-json '["pnpm","run","test:e2e"]' --json

printf '%s\n' 'Verify the follow-up change.' |
  dry-worker resume --backend codex --session-id "$session_id" --workspace "$workspace" \
    --browser --worktree "$PWD" --test-argv-json '["pnpm","run","test:e2e"]' --json
```

The runner uses the real checkout as the working directory and gives the native worker that round's launcher. The test inherits the runner's launch environment, so it can use the project's dependencies, browser cache, and a host loopback service.

- **Prerequisites:** install the project's dependencies and browser first. Confirm that the calling environment allows the filesystem, subprocess, and network access the test needs.
- **Paths:** the test command and URL come from the project. An executable such as `./.venv/bin/python` is relative to the worktree.
- **Scope:** `--temp-dir` and `--runtime-dir` apply to the native worker, not to the test. The test's network access comes from the runner's environment, not from `--web`.
- **Artifacts:** to have Drydock list a test's reports, have the project write them to `DRY_WORKER_BROWSER_ARTIFACTS`. Existing project output paths and services outside the attempt's process group keep their own lifecycle.

### Browser test results

Read `browser_test.attempts` for each attempt's `exit_code`, `log_path`, and `artifacts`. `metadata.exit_code` belongs to the native harness.

- A test killed by a signal reports `128 + signal`, in both the launcher and the attempt JSON.
- An attempt interrupted by round cancellation or timeout can have a null exit code.
- The round fails when the worker reply is valid but has no attempt (`browser_test_not_run`), when the final test fails (`browser_test_failed`), or when it does not finish normally (`browser_test_error`).
- `browser_cleanup_failed` means the runner could not finish cleaning up the test's process group.
- `browser_runtime_unavailable` means preparation failed, for example a missing executable.
- `browser_policy_unavailable` means the native policy could not be verified or is unsupported for the installed harness version. Check `feature_support.browser` in `dry-worker backends --json`.
- A browser that fails to launch inside the project test leaves its diagnostics in that attempt's log.

## Report a Drydock issue

Create a local bug report with `dry-worker report-issue`, or append a follow-up to an existing report with `dry-worker report-issue add`. Both read one UTF-8 JSON object from stdin, write JSON to stdout, and work without enabled backends or installed native workers.

| Field | `report-issue` (create) | `report-issue add` (append) |
| --- | --- | --- |
| `report_id` | Omit (generated by Drydock; rejected if passed) | Required valid report ID (`YYYYMMDDTHHMMSSZ-<12hex>`) |
| `what_happened`, `impact`, `action_taken` | Required non-blank strings | Optional; omit unchanged questions (explicit `null` is rejected) |
| `evidence_location` | Required object: `backend` (single-line string), `session_id` (native UUID or explicit `null`), optional `reference` (required when `session_id` is `null`) | Optional; when passed, must be a complete object following the same rules |

At least one of the four questions is required on `add`. Keep `report_id` (the bug report identifier) separate from `session_id` (the worker's native harness session).

Create a report when dispatch failed before a session was obtained, then append a follow-up using the `report_id` from the real receipt:

```sh
receipt=$(printf '%s' '{"what_happened":"Worker process failed to start.","impact":"Planned test did not run.","action_taken":"Saved CLI stderr for follow-up.","evidence_location":{"backend":"codex","session_id":null,"reference":"No session created; check the CLI stderr from this call."}}' |
  dry-worker report-issue)
report_id=$(python3 -c 'import json, sys; print(json.loads(sys.argv[1])["report_id"])' "$receipt")

python3 -c 'import json, sys; print(json.dumps({"report_id": sys.argv[1], "action_taken": "Re-ran the same test outside the worker and it passed, narrowing the issue to the worker environment."}))' "$report_id" |
  dry-worker report-issue add
```

If a submission fails validation (exit `2`), fix every path listed in `error.fields` and resubmit:

```sh
# Missing impact and evidence_location.session_id -> exit 2 with both paths in error.fields
printf '%s' '{"what_happened":"Worker exited without test output.","action_taken":"Saved stderr.","evidence_location":{"backend":"codex"}}' |
  dry-worker report-issue

# Resubmit with both fields fixed -> exit 0
printf '%s' '{"what_happened":"Worker exited without test output.","impact":"Tests were not verified.","action_taken":"Saved stderr.","evidence_location":{"backend":"codex","session_id":null,"reference":"Process exited before creating a session."}}' |
  dry-worker report-issue
```

### Report receipts and errors

- **Success (exit `0`):** stdout prints `{"report_id": "...", "path": "/abs/path/..."}`.
- **Input or validation error (exit `2`):** stdout prints `{"error": {"code": "...", "message": "...", "fields": [...]}}` and stderr prints a short summary.
  - `invalid_report_input`: stdin is not valid UTF-8 or not a single valid JSON value (`fields` is empty).
  - `invalid_report`: schema or field failure. All failing paths and reasons (such as `required`, `wrong_type`, `blank`, `invalid_format`, `unknown_field`, `at_least_one_question`) are returned together—for example `impact` and `evidence_location.session_id`. Fix every reported field and resubmit.
- **Lookup or storage error (exit `1`):** `report_not_found` when a valid `report_id` has no matching local report, or `report_storage_failed` for permission, symlink, lock, or I/O failures (`fields` is empty).

Reports live under `~/.drydock-agents/bug-reports/YYYY-MM/<report_id>.md` (UTC creation month, owner-only `0700`/`0600`) and remain until the user manually deletes them. Cite local paths and concise summaries instead of pasting credentials; original logs keep their own lifecycle. If a reply is lost after submission, check the local report before resubmitting to avoid duplicates.

## Older runners

- A runner without `--input-format` takes context and requirements inside the task text.
- A round result with `status` and without `request` and `metadata` comes from a runner before 0.6.0. On success, its answer is in `structured_response.answer`, or in `response` as text when `structured_response` is absent. Its flat `model` holds the reported model when available, otherwise the requested model. Other settings and execution details are at its top level, and its `usage` is the native harness's own object.
