# Dispatch through the background CLI

The option table in [SKILL.md](../SKILL.md#4-set-this-rounds-options) maps each need to its CLI flag. This page covers the commands and output.

## Check the backend

Run `dry-worker backends --json`. Check that the chosen backend is `enabled` and `available`, and read `feature_support` before using `--worktree` or `--browser`. If its profile needs authentication or setup, give the user the `reason` and `remedy`. The user runs the interactive `dry-worker init` in their own terminal.

## Start a round

Run the command in the host's background execution facility. Write the task to stdin as UTF-8 and close stdin when the message is complete:

```sh
printf '%s' "$task" | dry-worker start --backend "$backend" --json
```

To pass `context` and `requirements`, add `--input-format json` and send a JSON object with a required `task`, an optional `context`, and an optional ordered `requirements` array of strings. `--json` controls only the output format. With the default text input, stdin can hold any text, including JSON examples.

```sh
printf '%s' '{"task":"Compare the two designs","context":"Both services run for one week","requirements":["List two compatibility risks"]}' |
  dry-worker start --backend "$backend" --input-format json --json
```

Add the round options from the table. Create the directories before dispatch:

```sh
printf '%s' 'Run .venv/bin/python -m pytest from /projects/service and report the test exit code.' |
  dry-worker start --backend agy --json --worktree /projects/service \
    --temp-dir /scratch/service-tests --runtime-dir /opt/python/3.12 \
    --test-argv-json '[".venv/bin/python","-m","pytest"]'
```

## Resume

Pass the native binding from the previous result and only the follow-up text. Add this round's options separately; `--workspace` is the binding, not an access grant.

```sh
printf '%s' "$followup" | dry-worker resume --backend "$backend" \
  --session-id "$session_id" --workspace "$workspace" --json
```

## Read the result

Monitor stdout, stderr, and the process exit code.

- **Progress:** in text mode, `start` and `resume` write one line such as `Backend: Claude Code` to stderr when the worker enters preparation. With `--json`, add `--progress` to get that line. Stdout still holds one final JSON object, and diagnostics still go to stderr.
- **Success:** `structured_response` holds `answer` and an `artifacts` array of worker-declared paths. Text output carries the complete answer.
- **Failure:** read `error.code`, `error.field`, `error.detail`, and `error.remedy` when present, and any raw or partial text in `response`. `incomplete` covers cases such as an invalid response format or a timeout. `execution_failed` marks an execution failure. `workspace_access_unsupported` names a combination the native harness cannot provide.
- **Interrupted observation:** inspect whatever outcome is available before considering a new dispatch.

## Web access

When to use it: [Optional features](../SKILL.md#optional-features). Add `--web` to `start` or `resume` for the round that needs it:

```sh
printf '%s' 'Summarize the changes in the latest release notes of the project.' |
  dry-worker start --backend "$backend" --web --json
```

`--web` changes only the worker's tools. The native harness policy still decides which requests are allowed. The result's `web` and `permissions.web` fields report the setting for the round. Check the worker's tool results to see whether a fetch or search actually ran.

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

Read `browser_test.attempts` for each attempt's `exit_code`, `log_path`, and `artifacts`. The top-level `exit_code` belongs to the native harness.

- A test killed by a signal reports `128 + signal`, in both the launcher and the attempt JSON.
- An attempt interrupted by round cancellation or timeout can have a null exit code.
- The round fails when the worker reply is valid but has no attempt (`browser_test_not_run`), when the final test fails (`browser_test_failed`), or when it does not finish normally (`browser_test_error`).
- `browser_cleanup_failed` means the runner could not finish cleaning up the test's process group.
- `browser_runtime_unavailable` means preparation failed, for example a missing executable.
- `browser_policy_unavailable` means the native policy could not be verified or is unsupported for the installed harness version. Check `feature_support.browser` in `dry-worker backends --json`.
- A browser that fails to launch inside the project test leaves its diagnostics in that attempt's log.

## Older runners

- A runner without `--input-format` takes `context` and `requirements` inside the task text.
- `response` alone carries the answer when `structured_response` is absent.
