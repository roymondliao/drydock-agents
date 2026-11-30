# Drydock Agents

從 CLI 或具備 MCP Tasks 的 host 派工給 Claude Code、Codex 或 Antigravity CLI，再用同一原生對話追問。

[設定專用 worker profile](docs/Worker-Profiles.md) · [派工與權限說明](docs/Dry-Mode-Worker.md) · [安裝與更新 host plugin](plugins/README.md)

[開發者手動驗收](docs/Developer-Manual-Testing.md) · [AI agent 測試手冊](docs/Agent-Testing-Guide.md)

## 手動設定 MCP

三家 host plugin 提供派工 skill。需要 MCP 時，請在 main-agent host 註冊名為 `dry-worker` 的 stdio server。以下兩份範例使用本 repo 的 uv 環境。先在 Drydock checkout 執行一次 `uv sync --locked`，並確認 host 的 PATH 找得到 `uv`。

### Claude Code

在 Drydock checkout 內啟動 Claude Code 時，專案的 `.mcp.json` 如下。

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

### Codex

同一個 server 在專案的 `.codex/config.toml` 使用 TOML 語法。

```toml
[mcp_servers.dry-worker]
command = "uv"
args = ["run", "--no-sync", "dry-worker", "mcp"]
```

### 從其他專案使用

若 host 的工作目錄在其他 repo，將上面任一範例的 `args` 改為 `["run", "--project", "/absolute/path/to/drydock-agents", "--no-sync", "dry-worker", "mcp"]`，並換成實際的 Drydock checkout 絕對路徑。`--no-sync` 使用該 checkout 已準備好的環境。

若已依[安裝指南](plugins/README.md)把 CLI 安裝到 host 的 PATH，則可直接設 `command` 為 `dry-worker`、`args` 為 `["mcp"]`。agy 也可在自己的 MCP 設定中使用 `mcpServers.dry-worker` 的 `command` 與 `args`。重新載入 host 的 MCP 設定後，呼叫 `list_backends` 確認連線。只使用背景 CLI 派工時可略過本節。
