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
