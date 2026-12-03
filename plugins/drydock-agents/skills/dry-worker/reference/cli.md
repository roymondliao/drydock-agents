# Dispatch through the background CLI

Use the host's shell to run `dry-worker backends --json`. Check that the requested backend is enabled and available. If its dedicated profile needs authentication, pass the diagnostic and setup instructions to the user. The user runs interactive `dry-worker init` in their terminal.

Run the chosen command in the host's background execution facility. Supply the task as UTF-8 stdin and close stdin when the message is complete. For a shell that already holds the text in a variable, use:

```sh
printf '%s' "$task" | dry-worker start --backend "$backend" --json
```

Use `--input-format json` on a runner that advertises it to pass a UTF-8 JSON object with a required `task`, optional `context`, and optional ordered `requirements` array of strings. `--json` selects output format independently. Plain stdin can contain any task text, including JSON examples.

```sh
printf '%s' '{"task":"Compare the two designs","context":"Both services run for one week","requirements":["List two compatibility risks"]}' |
  dry-worker start --backend "$backend" --input-format json --json
```

To continue, use the native binding fields from the previous result and supply only the follow-up text:

```sh
printf '%s' "$followup" | dry-worker resume --backend "$backend" \
  --session-id "$session_id" --workspace "$workspace" --json
```

Both `start` and `resume` accept absolute directory options. Use `--worktree` for the checkout, `--temp-dir` for writable scratch space and one `--runtime-dir` per authorized external runtime. Use `--test-argv-json` for a JSON array containing an executable and its arguments.

```sh
printf '%s' 'Run .venv/bin/python -m pytest from /projects/service and report the test exit code.' |
  dry-worker start --backend agy --json --worktree /projects/service \
    --temp-dir /scratch/service-tests --runtime-dir /opt/python/3.12 \
    --test-argv-json '[".venv/bin/python","-m","pytest"]'
```

Prepare the directories before dispatch. On resume, keep `--workspace` from the previous result and pass the current round's options separately. Read `workspace_access_unsupported` details for unavailable native combinations.

Monitor stdout, stderr, and the process exit code. Success includes `structured_response` with `answer` and an `artifacts` array of worker-declared paths. The legacy `response` field and the default text output still carry the complete answer. On failure, read `error.code`, `error.field`, `error.detail`, and `error.remedy` when present, along with any raw or partial response. `incomplete` covers cases such as invalid response format or timeout. `execution_failed` identifies an execution failure. Inspect the available outcome before considering a new dispatch after interrupted observation.

In text mode, `start` and `resume` write one line such as `Backend: Claude Code` to stderr as soon as the selected worker enters preparation. With `--json`, add `--progress` to see that line on stderr. Stdout still contains a single final JSON object, and diagnostics still go to stderr.

## Browser tests

Use `--browser` when the user authorizes running the project's browser test with the runner's host permissions. Pass the existing absolute worktree and the project's actual argv. The runner inherits its launch environment, uses the real checkout as cwd, and makes that round's launcher available to the native worker. The project can use its existing dependencies, browser cache, and a host loopback service. Confirm that the calling environment permits the required filesystem, subprocess, and network access.

```sh
cd /projects/service
printf '%s\n' 'Fix the login test and verify it.' |
  dry-worker start --backend codex --browser --worktree "$PWD" \
    --test-argv-json '["pnpm","run","test:e2e"]' --json

printf '%s\n' 'Verify the follow-up change.' |
  dry-worker resume --backend codex --session-id "$session_id" --workspace "$workspace" \
    --browser --worktree "$PWD" --test-argv-json '["pnpm","run","test:e2e"]' --json
```

The test command and URL come from the project. An executable such as `./.venv/bin/python` is relative to the worktree. Install the project's dependencies and browser before dispatch. `--temp-dir` and `--runtime-dir` apply to native worker access. The test uses the runner's environment.

Read `browser_test.attempts` for each test's `exit_code`, `log_path`, and `artifacts`. The launcher and attempt JSON both use the shell status `128 + signal` for a test killed by a signal. Runner cancellation and timeout can leave the attempt's exit code null. The top-level exit code belongs to the native harness. For attempt-specific collection, have the project write reports to `DRY_WORKER_BROWSER_ARTIFACTS`. Existing project output paths and services outside the attempt's process group keep their own lifecycle.

A valid worker reply with no attempt or an unsuccessful final test fails the round. `browser_runtime_unavailable` identifies a preparation failure such as a missing executable. `browser_policy_unavailable` identifies an unverifiable or unsupported native policy. A browser that fails to launch inside the project test leaves diagnostics in that attempt's log. Verified macOS harness versions are Codex 0.172.0, Claude Code 2.1.335, and Agy 1.5.22. `--web` only changes native worker tools.
