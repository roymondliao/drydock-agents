# Drydock Agents

從 CLI 或具備 MCP Tasks 的 host 派工給 Claude Code、Codex 或 Antigravity CLI，再用同一原生對話追問。

[設定專用 worker profile](docs/Worker-Profiles.md) · [派工與權限說明](docs/Dry-Mode-Worker.md) · [安裝與更新 host plugin](plugins/README.md)

[開發者手動驗收](docs/Developer-Manual-Testing.md) · [AI agent 測試手冊](docs/Agent-Testing-Guide.md)

## 手動設定 MCP

### 從已安裝的 Drydock 載入 Claude Code skill

依 [安裝指南](plugins/README.md)安裝 Drydock CLI。在要使用的專案目錄，把已安裝的執行檔以絕對路徑註冊為本機 STDIO server。

```sh
claude mcp add --transport stdio --scope local dry-worker -- /absolute/path/to/dry-worker mcp
```

開啟新的 Claude Code 互動 session，以 `/mcp` 確認連線、用 `/skills` 查找派工 skill，再輸入 `/dry-worker:dry-worker <派工需求>`。冒號前是註冊的 server 名稱，冒號後是 skill 名稱。Claude Code 會經 MCP 載入指引和所需參考文件。實際派工仍依 worker 啟用清單、工具授權和逐請求 Tasks 能力運作。

MCP skills 為 Claude Code v2.1.331 起的 beta，需要支援的互動介面、模型、Anthropic 直連及帳號與組織政策。請在符合條件的 session 驗證，`claude -p` 和自訂 `ANTHROPIC_BASE_URL` 不支援這項互動功能。[Claude Code 適用條件](https://code.claude.com/docs/en/mcp#where-mcp-skills-are-supported)

Codex、agy、使用 CLI 派工的環境，以及無法透過 MCP 載入 skill 的 Claude Code，可用原生 plugin 安裝同一份指引。已註冊 MCP server 的 host 也可繼續直接使用原有工具。[各 host 的 plugin 安裝與更新](plugins/README.md)

### 從 Drydock checkout 設定

以下兩份範例使用本 repo 的 uv 環境。先在 Drydock checkout 執行一次 `uv sync --locked`，並確認 host 的 PATH 找得到 `uv`。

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
