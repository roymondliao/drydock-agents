# Skills over MCP 驗收紀錄

2026-11-30，macOS arm64，CPython 3.14.8，uv 0.12.0。使用 lockfile 的 FastMCP、FastMCP Slim、FastMCP Tasks 4.2.6 與 MCP、MCP Types 2.3.0。

## 已安裝 wheel

- `uv build` 先建 `drydock_agents-0.1.0.tar.gz`，再從該 sdist 建出 `drydock_agents-0.1.0-py3-none-any.whl`。比對 sdist、wheel、暫存 venv 內的安裝檔與 Claude／Codex／agy 的本機 plugin bundle，三份檔案均與維護來源逐 byte 相同。
- Wheel 以 uv_build distribution data 存放於 `.data/data/dry-worker/`。安裝後的 distribution RECORD 包含 `../../../dry-worker/SKILL.md`，由發行套件的 metadata 解析。新 venv 以 `python -I` 驗證 import 來自該 venv 的 site-packages，`direct_url.json` 指向 wheel。本輪安裝依賴來自鎖定的本機 uv 快取。
- 在 repo 外 cwd、移除 `PYTHONPATH` 後，用這個 venv 的實際 `bin/dry-worker mcp` 完成下列 wire 驗證。現有 editable 環境也從 repo 外通過相同的 skill 查詢和資源比對。

## STDIO 與派工相容性

| 請求或情境 | 實際結果 |
| --- | --- |
| `server/discover` | 同一 server 公布 `io.modelcontextprotocol/skills` 與 `io.modelcontextprotocol/tasks`。 |
| `skills/list`、`skills/get` | 唯一項目為 `dry-worker`，入口 `skill://dry-worker/SKILL.md`。兩個方法回傳相同的 description、三筆 URI、檔案大小與 SHA-256 manifest。 |
| `resources/read` | `SKILL.md` 1952 bytes、`reference/cli.md` 1213 bytes、`reference/mcp.md` 1870 bytes。實際讀回的 bytes 以及 manifest digest 均與維護來源一致。讀取 `skill://dry-worker/reference/missing.md` 回 `-32602`、`Resource not found`。 |
| 無派工作用 | 隔離替身的 worker 啟動計數為零，沒有建立 worker workspace 或寫入啟用清單。 |
| 安裝損毀 | 模擬 RECORD 缺入口、reference 缺檔、無效 frontmatter。載入失敗會指出相關路徑及原因，並提示重新安裝 `drydock-agents`。 |
| 原工具與 Tasks | 沒有宣告 Skills 的 client 仍可列舉既有工具。只有 Tasks 的 client 能派工、以 handle 取得完整結果，再用相同 backend、session ID、workspace 續接。缺 Tasks 時保留 `-32021` 與既有能力和 CLI 指引。 |

## 乾淨 Claude Code 互動 session

實際以 **Claude Code 2.1.332** 開啟 PTY 互動 session，cwd 在 repo 外，以暫存 HOME 和空白 Claude config 啟動。使用 `--strict-mcp-config --mcp-config <暫存 JSON>`，其中只有名為 `dry-worker` 的本機 STDIO server，指向上述已安裝 wheel 的執行檔。Debug 記錄顯示 `Total plugin skills loaded: 0`。

這個 profile 的 `claude auth status --json` 回 exit 1、`loggedIn: false`、`authMethod: none`。互動 PTY 回 `Unable to connect to Anthropic services`，`api.anthropic.com: ENOTFOUND` 並以 exit 1 結束。連線失敗發生在進入對話前，未觀察到 Claude 連上 MCP server、執行 `skills/list` 或顯示 `/dry-worker:dry-worker`。名稱可見、實際檔案載入、Tasks 派工、終態 session ID 與主對話交付仍待原生驗收。本輪未代登入或變更權限。這項互動驗收需要 Claude Code 支援的模型、Anthropic 直連及符合條件的授權與組織政策。 [Claude Code 適用條件](https://code.claude.com/docs/en/mcp#where-mcp-skills-are-supported)

本機暫存證據位於 `/tmp/drydock-skills.W9xTAVR1`。發行檔在 `dist/`，原生 PTY 與 debug 記錄在 `native-3t0k2woq/`。這些是本機暫存產物。

## 重跑

已安裝 wheel、STDIO 和 Tasks 相容性組共 **31 passed**。首次 worker 設定與 CLI 回歸組共 **24 passed**。Ruff、ty、`uv lock --check` 和 `git diff --check` 通過。

從 checkout 根目錄執行。離線重跑可在 uv 快取有鎖定依賴時加 `--offline`。

```sh
repo="$PWD"
work="$(mktemp -d /tmp/drydock-skills.XXXXXXXX)"
uv build "$repo" --out-dir "$work/dist"
UV_PROJECT_ENVIRONMENT="$work/venv" uv sync --project "$repo" \
  --locked --no-dev --no-install-project --python "$repo/.venv/bin/python"
uv pip install --python "$work/venv/bin/python" --no-deps "$work"/dist/*.whl
env -u PYTHONPATH -u DRY_WORKER_TEST_NATIVE_CLAUDE -u DRY_WORKER_TEST_NATIVE_CODEX \
  -u DRY_WORKER_TEST_NATIVE_AGY DRY_WORKER_TEST_SKILLS_WHEEL="$work/venv/bin/dry-worker" \
  "$repo/.venv/bin/python" -m pytest -q tests/integration/test_mcp_skills.py \
  tests/integration/test_mcp.py tests/integration/test_resume.py
env -u DRY_WORKER_TEST_NATIVE_CLAUDE -u DRY_WORKER_TEST_NATIVE_CODEX \
  -u DRY_WORKER_TEST_NATIVE_AGY "$repo/.venv/bin/python" -m pytest -q \
  tests/integration/test_worker_onboarding.py tests/integration/test_cli.py
"$repo/.venv/bin/python" scripts/build_plugin_bundle.py "$work/plugin-bundle"
ruff check src tests plugins
ruff format --check src tests plugins
ty check --python .venv src tests plugins
git diff --check
```

原生端到端重跑使用已有合格授權、無本機 Drydock plugin 的乾淨互動測試 profile。以絕對路徑只註冊 wheel 的 `dry-worker mcp`，從 repo 外開啟新的 session，保留 host debug 與 STDIO 流量。以 `/skills` 查名稱，再輸入 `/dry-worker:dry-worker`，附上唯一代號，要求經 MCP 派給已啟用的 worker 並原樣回傳代號。逐一核對 `skills/list`、`resources/read`、`start` 的 handle、終態的 session ID 和完整回覆，以及主對話交付的代號。若 host 拒絕授權，記錄其拒絕和最後到達的步驟。 [LLD 驗收矩陣](./LLD.md#驗收矩陣)
