# Drydock Agents

**English** · [繁體中文](README.zh-TW.md)

Drydock Agents lets you use an existing agent subscription to work more directly with the underlying LLM, without switching to API mode. An agent harness can load project instructions, plugin prompts, and tool descriptions before the model even sees your question. Drydock’s **dry mode** reduces that extra input so the harness has less influence on how the model approaches your task.

Drydock runs Claude Code, Codex, or Antigravity CLI (agy) in a private workspace with a dedicated profile. It uses each CLI’s native controls to limit what gets loaded while preserving subscription sign-in, session continuity, permissions, and sandbox policies. The degree of filtering depends on the CLI. [Worker tools, context, and permissions](docs/Dry-Mode-Worker.md)

The project was inspired by [@skirano’s post on X](https://x.com/skirano/status/2123524161192743060).

## Getting started

Install `uv` and at least one worker CLI. Make sure the executable you want to use (`claude`, `codex`, or `agy`) is on your PATH. Use a compatible Python interpreter, then install Drydock from GitHub and select your workers. [Package metadata](pyproject.toml) · [Project Python version](.python-version)

```sh
uv tool install 'git+https://github.com/roymondliao/drydock-agents.git'
uv tool update-shell
# If this updates your PATH, open a new terminal before continuing.
dry-worker --version
dry-worker init
dry-worker init --check
dry-worker backends --json
```

In `init`, use the arrow keys to move, Space to select workers, and Enter to confirm. Each worker uses a profile under `~/.drydock-agents/<backend>/`. If sign-in is needed, the worker CLI handles it. `init --check` reports whether each enabled worker is signed in, without changing anything. Add `--backend codex` to check only one. The Drydock CLI and MCP server share the saved worker selection for your OS account. [Worker profiles and setup](docs/Worker-Profiles.md)

### Upgrade the CLI

If you installed Drydock with the GitHub URL above, upgrade from the same source after the changes you want reach the default branch.

```sh
uv tool upgrade drydock-agents
dry-worker --version
```

If you pinned a tag or commit at installation, run `uv tool install` again with the new Git ref. Update any separately installed host plugin through its own installer. [Plugin update instructions](plugins/README.md)

### Install the dispatch skill with Vercel Skills

From the project where you use your main agent, run:

```sh
npx skills add roymondliao/drydock-agents --skill dry-worker
```

Choose your agent when prompted, or add `-a codex` to target Codex directly. The default scope is the current project; add `-g` for use across projects. This installs the dispatch instructions. The `uv` command above installs the worker CLI, and MCP users also register the server as described below. [Vercel Skills CLI](https://github.com/vercel-labs/skills)

### Delegate from your main agent

| Interface | How the main agent delegates and receives results |
| --- | --- |
| Background CLI | Install the dispatch skill with Vercel Skills or your host’s native plugin. The host can run `dry-worker start` or `resume` in the background while the main agent continues other work, then collect stdout and the exit code. [Plugin installation and updates](plugins/README.md) · [CLI usage](plugins/drydock-agents/skills/dry-worker/reference/cli.md) |
| MCP | Register the local `dry-worker mcp` server. A host with MCP Tasks support can call `start` or `resume` and follow the returned task handle. Claude Code sessions with Skills over MCP support can also load the dispatch instructions from the server. Other hosts can get those instructions from their native plugin. [MCP dispatch guide](plugins/drydock-agents/skills/dry-worker/reference/mcp.md) |

Both paths accept a round's task and optional context and requirements. CLI stdin accepts UTF-8 task text by default. Use `--input-format json` to supply a request object. Successful JSON and MCP results include `response` with the complete answer and any worker-declared artifact paths. The main agent evaluates the answer and checks requested artifacts. For a correction, it can explicitly resume the same native conversation. [Worker I/O acceptance](changes/20261201_worker_io_contract/ACCEPTANCE.md)

### Run a browser test during a worker round

Prepare the checkout's test dependencies and browser on the host. The Drydock CLI or stdio MCP server needs permission to enter the worktree, launch the test command and browser, and reach the test app. The test runs with the runner's host permissions and inherited environment. Request it only when you authorize running the project code, including the worker's changes. The worker itself still uses its native sandbox. [Runtime and policy acceptance](changes/20261203_worker_browser_e2e/ACCEPTANCE.md#task-008)

Run this from the project's actual worktree after installing the dependencies for its `test:e2e` script.

```sh
printf '%s\n' 'Fix the login button and verify the browser test.' |
  dry-worker start --backend codex --browser --worktree "$PWD" \
    --test-argv-json '["pnpm","run","test:e2e"]' --json
```

For MCP `start`, send `browser: true` and `workspace_access` with the absolute `worktree` and the same `test_argv` array. Continue with the returned `backend`, `session_id`, and `workspace`, and supply browser options for the new round. Read `browser_test.attempts` for test exit codes, logs, and artifacts. The round passes when the worker reply validates and the last test passes. [CLI start and resume](plugins/drydock-agents/skills/dry-worker/reference/cli.md#browser-tests) · [MCP start and resume](plugins/drydock-agents/skills/dry-worker/reference/mcp.md#browser-tests)

The project command chooses Chromium, its launch flags, and the app URL. It can connect to an existing host loopback service. Report paths normally stay where the project writes them. To list attempt-specific artifacts in the result, write them to `DRY_WORKER_BROWSER_ARTIFACTS`. A timed-out or cancelled round reaps its test process group. Project services outside that group keep their own lifecycle. `--web` controls native worker tools separately. [Host execution and results](changes/20261203_worker_browser_e2e/LLD.md#host-執行與產物)

### Clean up old worker conversations

Worker conversations stay in the dedicated profiles so you can resume them. To remove old ones, run `cleanup` yourself in a terminal. Dispatch never triggers it, and MCP has no cleanup tool.

```sh
dry-worker cleanup --older-than 30d --dry-run
dry-worker cleanup --backend claude --older-than 30d
```

`--older-than` is always required. Without `--dry-run`, the command shows a preview and asks once before deleting. Omit `--backend` to include every enabled worker. Deleted conversations cannot be resumed. Do not run the native CLIs on these worker profiles during cleanup, because Drydock cannot lock them out. [Cleanup rules and exit codes](docs/Worker-Profiles.md#清理舊對話)

<a name="手動設定-mcp"></a>

## Manual MCP setup

### Load the skill in Claude Code

After installing the CLI, run this command in the project where you want to use Drydock. Substitute the absolute path to your installed executable. [Installation guide](plugins/README.md)

```sh
claude mcp add --transport stdio --scope local dry-worker -- /absolute/path/to/dry-worker mcp
```

Open a new interactive Claude Code session. Use `/mcp` to check the connection, find the skill in `/skills`, and invoke it with `/dry-worker:dry-worker <your task>`. The first name identifies the registered server and the second identifies the skill. Dispatch uses the enabled workers, tool permissions, and Tasks capability for that request.

Claude Code support for MCP skills depends on the interactive client, model, direct Anthropic connection, account, and organization policy. The beta excludes `claude -p` and custom `ANTHROPIC_BASE_URL` connections. [Claude Code availability](https://code.claude.com/docs/en/mcp#where-mcp-skills-are-supported)

Drydock verified serving the skill and its references from an installed wheel. An independent interactive Claude Code run also verified browser dispatch over stdio MCP. [Skill distribution](changes/20261130_skills_over_mcp/ACCEPTANCE.md) · [Browser dispatch acceptance](changes/20261203_worker_browser_e2e/ACCEPTANCE.md#task-008)

### Run the server from a Drydock checkout

Run `uv sync --locked` once in the checkout and make sure the host can find `uv` on its PATH.

#### Claude Code

For Claude Code started in the checkout, the project’s `.mcp.json` uses this configuration.

```json
{
  "mcpServers": {
    "dry-worker": {
      "type": "stdio",
      "command": "uv",
      "args": ["run", "--no-sync", "dry-worker", "mcp"]
    }
  }
}
```

#### Codex

Codex registers the same server in the project’s `.codex/config.toml`.

```toml
[mcp_servers.dry-worker]
command = "uv"
args = ["run", "--no-sync", "dry-worker", "mcp"]
```

### Use Drydock from another project

If the host runs in another repository, set `args` in either example to `["run", "--project", "/absolute/path/to/drydock-agents", "--no-sync", "dry-worker", "mcp"]`. Supply the path to your checkout so `uv` uses the environment you prepared there.

If the installed CLI is on the host’s PATH, set `command` to `dry-worker` and `args` to `["mcp"]`. In agy, use the same command and arguments under `mcpServers.dry-worker`. Reload the host’s MCP configuration and call `list_backends` to check the connection. MCP setup is optional for background CLI dispatch.

## Development and verification

[System design](docs/System-Design.md) · [Developer testing guide](docs/Developer-Manual-Testing.md) · [Agent testing guide](docs/Agent-Testing-Guide.md)
