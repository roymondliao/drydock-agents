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

Enable `--browser` only for a requested browser test. Pass an existing absolute `--worktree` and a nonempty `--test-argv-json`. Drydock gives the worker a fresh fixed launcher for the round. The test command runs inside Docker with a read-only checkout snapshot, a private `/tmp`, and loopback for the app and browser.

The host needs a working Docker CLI, a selected local Unix-socket context, and `DRY_WORKER_BROWSER_IMAGE` naming an already-loaded Linux image for the engine architecture. The image needs `/bin/sh`, `readlink -f`, the test executable, Chromium and its runtime libraries, and the project's dependencies. Drydock checks that Chromium can run `--version` as the container user before dispatch. It looks in `/usr/bin` for `chromium`, `chromium-browser` or `google-chrome`, and checks the standard Chromium and headless-shell directories under `/ms-playwright`. For another location, set `DRY_WORKER_CHROMIUM_EXECUTABLE` to an absolute path in the image's `ENV`. Configure your test framework to use that browser where necessary.

Install pnpm and the project's pinned dependencies into the image ahead of time. For a single-package app with dependencies in `/opt/project/node_modules`, install this example as an executable `/usr/local/bin/project-e2e` in the image. Use the scratch copy when the app expects project-local dependencies or writes build output.

```sh
#!/bin/sh
set -eu
project=$(mktemp -d /tmp/project-e2e.XXXXXX)
cp -R /worktree/. "$project/"
ln -s /opt/project/node_modules "$project/node_modules"
cd "$project"
exec pnpm run test:e2e "$@"
```

Use a clean checkout without host `node_modules`, pnpm stores, or virtual environments. Drydock copies ordinary files, skips Git metadata and known credential paths, and rejects symlinks, hardlinks, special files, and detected nested mounts. `--runtime-dir` applies to native worker access. It does not mount a host runtime into the test container.

```sh
export DRY_WORKER_BROWSER_IMAGE=my-project-e2e:local
printf '%s\n' 'Fix the login test and verify it.' |
  dry-worker start --backend codex --browser --worktree "$PWD" \
    --test-argv-json '["/usr/local/bin/project-e2e"]' --json

printf '%s\n' 'Verify the follow-up change.' |
  dry-worker resume --backend codex --session-id "$session_id" --workspace "$workspace" \
    --browser --worktree "$PWD" --test-argv-json '["/usr/local/bin/project-e2e"]' --json
```

Read `browser_test.attempts` for each test's `exit_code`, `log_path`, and `artifacts`. Write test reports to `DRY_WORKER_BROWSER_ARTIFACTS` inside the container to make them available after cleanup. The top-level exit code belongs to the harness. A valid reply with no test attempt or a failing final attempt still fails the round. Read `browser_runtime_unavailable` for image and Docker setup failures, and `browser_policy_unavailable` for unsupported or unverifiable native policies. Verified macOS versions are Codex 0.172.0, Claude Code 2.1.335, and Agy 1.5.22. The browser round's network policy is unchanged by `--web`.
