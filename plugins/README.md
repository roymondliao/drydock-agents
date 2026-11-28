# Native host plugins

Build a local bundle from the repository root. Install the `dry-worker` CLI first and confirm that the host can resolve it on its PATH.

```sh
python plugins/package.py /path/to/new/drydock-bundle
```

Use `--cli-only` to build a bundle that contains the dispatch skill and omits the MCP registration. All three plugins include the same source skill from `skills/dry-worker/SKILL.md`.

| Host | Installation |
| --- | --- |
| Claude Code | `claude plugin marketplace add /path/to/drydock-bundle`, then `claude plugin install drydock-agents@drydock-local`. For one session, use `claude --plugin-dir /path/to/drydock-bundle/plugins/claude`. |
| Codex | `codex plugin marketplace add /path/to/drydock-bundle`, then `codex plugin add drydock-agents@drydock-local`. Use a version with the native `plugin` subcommand. |
| Antigravity CLI | `agy plugin install /path/to/drydock-bundle/plugins/agy`. Use `agy plugin list` to check the installed skill. |

Open a fresh host session, ask it to delegate a task via the skill, and retain the result's backend, session ID and workspace for follow-up. The host's native permissions determine whether it can execute the CLI or call the registered MCP server. If MCP Tasks support is unknown, the skill asks the host to try the requested operation once and follow any task handle returned.

[Phase 4 verification and reproduction](../changes/20261126_phase_04_host_backend_dispatch/ACCEPTANCE.md)
