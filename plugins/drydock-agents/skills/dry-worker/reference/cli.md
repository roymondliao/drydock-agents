# Dispatch through the background CLI

Use the host's shell to run `dry-worker backends --json`. Check that the requested backend is enabled and available. If its dedicated profile needs authentication, pass the diagnostic and setup instructions to the user. The user runs interactive `dry-worker init` in their terminal.

Run the chosen command in the host's background execution facility. Supply the task as UTF-8 stdin and close stdin when the message is complete. For a shell that already holds the text in a variable, use:

```sh
printf '%s' "$task" | dry-worker start --backend "$backend" --json
```

To continue, use the native binding fields from the previous result and supply only the follow-up text:

```sh
printf '%s' "$followup" | dry-worker resume --backend "$backend" \
  --session-id "$session_id" --workspace "$workspace" --json
```

Monitor stdout, stderr, and the process exit code. On success, return the full JSON `response` to the user and retain the binding for another round. On failure, report the diagnostic, any partial answer, and requested artifacts actually present in the workspace. If observation was interrupted, inspect the available outcome before considering another dispatch.
