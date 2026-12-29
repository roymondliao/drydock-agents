# 清理 worker 聊天記錄的驗收

2026-12-17，macOS。[需求](README.md) · [任務](TASK-008-acceptance.md) · [使用說明](../../docs/Worker-Profiles.md#清理舊對話)

## 證據範圍

| 證據 | 實際執行 | 模擬 |
| --- | --- | --- |
| 離線跨入口測試 | Drydock CLI、stdio MCP server、確認提示、profile 鎖、三家 cleaner、Claude 檔案刪除 | codex 和 agy 指令、Claude worker、對話資料 |
| 隔離 adapter 驗證 | Drydock CLI、終端確認、Codex App Server、agy CLI、Claude 檔案操作 | 本機合成對話及隔離的 Claude fork 樣本 |
| [設計階段的原生實驗](VALIDATION.md) | 原生 Claude Code、Codex、agy | 對話資料。當時尚無 Drydock cleanup |

## 離線跨入口測試

```sh
.venv/bin/python -m pytest -q tests/integration/test_cleanup_acceptance.py
```

結果為 11 passed，58.61 秒。測試位於 [test_cleanup_acceptance.py](../../tests/integration/test_cleanup_acceptance.py)，經 [cli_entry.py](../../tests/fixtures/cli_entry.py) 將帳號目錄指向臨時目錄。假的 codex 和 agy 從收到的 `CODEX_HOME` 或 `HOME` 讀取對話。

每家都有一組過期對話、一組近期對話，以及一組主對話過期但關聯資料仍近期的對話。Codex 的近期孫對話已封存，Claude 的近期資料是工具輸出。

| 情境 | 觀察 |
| --- | --- |
| 預覽、拒絕 | 三家各列一筆。帳號目錄與 workspace 的檔案內容及修改時間不變，未送出刪除。 |
| 確認後重跑 | 每家只刪過期的一組，Codex 和 agy 各收到一次根 ID。日常 profile、專案記憶、`file-history`、白名單外檔案、瀏覽器結果和 workspace 不變。重跑為零候選，退出 0。 |
| 單一 backend | 只啟用 Claude 時仍可指定 agy，另外兩家不受影響。 |
| 部分失敗 | Codex 拒絕刪除且找不到 agy 時，Claude 照常完成，退出 1。排除問題後重跑，只處理剩下的兩組。 |
| 同時兩個 cleanup | 兩邊預覽相同，每組原生對話只收到一次刪除。後到者回報 Codex 忙碌，並繼續處理 agy。 |
| Ctrl+C | 在 Codex 刪除途中送出 SIGINT，退出 130。Claude 已完成、Codex 結果未明、agy 未處理。原生程序已回收，可立即重跑。 |
| 派工與清理互斥 | CLI 和 MCP 的 `start`、`resume` 四種組合都在獨占鎖釋放後才啟動 worker。worker 執行時，清理跳過 Claude 並完成另外兩家。單純派工沒有呼叫 codex 或 agy，也沒有刪除 Claude 舊對話。 |
| 確認期間有活動 | 等待確認時由 MCP 續接成功，該 Claude 對話、有變動的 Codex 對話均跳過，agy 新出現的過期對話留待下次。清理後仍可由 CLI 續接。 |

輸出均未出現對話標題或原生錯誤文字。

第一次執行時，Ctrl+C 情境的結果與退出碼正確，但終端出現 `CleanupError exception in shielded future` 的 traceback。主派工者修正 [execution.py](../../src/drydock_agents/core/execution.py) 後，同一項檢查通過。

## 隔離 adapter 驗證

另外以暫存驗證程式重建 [原生實驗](VALIDATION.md) 的資料，先直接呼叫 run_cleanup，再透過 [cli_entry.py](../../tests/fixtures/cli_entry.py) 啟動本次 checkout 的 CLI。每組使用獨立 FIXTURE_ACCOUNT_HOME 和隔離 HOME。未在既有帳號的對話上執行預覽或刪除。以下是本機手動驗證，未將暫存程式加入自動測試。

在虛擬終端執行 `cleanup --backend <backend> --older-than 30d`，依序加上 `--dry-run`、拒絕、同意及重跑。每家各測全過期、含近期資料兩種情境。共 24 次 CLI 呼叫，退出碼均為 0。預覽與拒絕後四筆資料均在，同意後分別保留零筆或三筆，重跑沒有新增刪除。

- Claude 採用四個主檔與各自的 `mcp-tasks/` 和非白名單目錄。第二組有三筆近期任務檔。兩組都保留其他目錄。另以 Claude Code 2.1.348 隔離實驗取得的主檔與 fork 檔重建共用快照硬連結。清理只移除過期主檔，近期 fork 及兩個快照連結均在，連結數仍為 2。
- Codex 0.178.0 使用合成 legacy rollout，agy 1.5.32 使用合成 SQLite 與父子摘要。A → B → C 為一組，D 獨立。僅 C 近期時保留整組，只刪 D。另用原生 `codex archive` 封存 C 後重跑上述兩種情境，共 8 次額外 CLI 呼叫，結果相同。

## 回歸與 pre-commit

使用 checkout 的 Python 3.14。各批次有重疊，分開記錄。

| 命令 | 結果 |
| --- | --- |
| `.venv/bin/python -m pytest -q tests/unit` | 918 passed |
| `.venv/bin/python -m pytest -q tests/integration/test_cleanup*.py tests/integration/test_cli.py` | 87 passed，含上列 11 個驗收案例與 Ctrl+C 修正 |
| `.venv/bin/python -m pytest -q tests/unit/test_runner.py tests/integration/test_worker_profiles.py tests/integration/test_browser_retention_runner.py tests/integration/test_mcp.py` | 79 passed，於 profile 鎖接入後、Ctrl+C 修正前執行 |
| `.venv/bin/pre-commit run --files <本次變更的檔案>` | 通過，含 Ruff 與 ty |

MCP 工具清單由 [test_mcp.py](../../tests/integration/test_mcp.py) 核對。

## 未驗證項目與限制

- 離線測試的 Claude worker 不寫入對話檔，續接造成的更新以修改檔案時間模擬。續接成功只證明 Drydock 的流程未受影響，未證明原生 Claude 能讀回保留的對話。
- 跨入口測試直接送 SIGINT。另由 [CLI 測試](../../tests/integration/test_cleanup_cli.py) 在虛擬終端傳送 Ctrl+C 字元。
- 離線測試只在 macOS 執行，未在 Linux 驗證。
- 原生 CLI 和沒有清理鎖的 Drydock 舊版不受鎖約束。最後一次重驗與刪除之間仍有競爭窗口。
