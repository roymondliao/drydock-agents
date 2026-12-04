# AI agent 測試手冊

接到 Drydock 測試任務時，先用公開入口重現使用者情境，再選能覆蓋該情境的測試。只審查時保留工作樹。歷史證據供比對版本，本次回報應附本次觀察。[開發者手動驗收](Developer-Manual-Testing.md)

## 選測試與執行

從 repo 根目錄執行 `git status --short --branch`、`git rev-parse --short HEAD` 和 `uv sync --locked`。預設使用暫存帳號、fixture 及獨立 workspace。針對改動從下表選擇測試檔，使用 `uv run --no-sync pytest -q <測試檔>`。

| 改動或問題 | 測試檔 | 要觀察的事 |
| --- | --- | --- |
| 首輪 CLI 或跨入口續接 | `tests/integration/test_cli.py`、`tests/integration/test_resume.py` | 全文、原生 ID、workspace、退出診斷、第二輪只有追問 |
| 固定任務與答案契約 | `tests/unit/test_worker_contract.py`、`tests/unit/test_runner.py`、`tests/integration/test_worker_io.py` | CLI／MCP 的實際訊息、終態與欄位診斷，無效輸入零次啟動，補答須明確 resume |
| MCP Tasks、中斷與交接 | `tests/integration/test_mcp.py`、`tests/integration/test_recovery.py` | handle、終態、EOF／取消回收、獨立 session、舊 handle 遺失 |
| Profile、CLI init 與 MCP 首次選擇 | `tests/integration/test_worker_profiles.py`、`tests/integration/test_worker_onboarding.py` | 逐請求 form／Tasks 能力、env／disk／unset、取消不寫、確認一次、子程序啟動次數 |
| Plugin 發行 | `scripts/sync_plugin_distribution.py --check`（以 `uv run` 執行） | 在已追蹤發行檔的 checkout 比對 marketplace 索引、manifest 與共用 skill |

需要跑完整 fixture 回歸時，明確關閉原生 opt-in。

```sh
DRY_WORKER_TEST_NATIVE_CLAUDE=0 DRY_WORKER_TEST_NATIVE_CODEX=0 \
  DRY_WORKER_TEST_NATIVE_AGY=0 DRY_WORKER_TEST_NATIVE_IO=0 uv run --no-sync pytest -q
```

## 原生與手動驗收

- 先確認任務授權的 backend、host、模型服務與 profile。原生 opt-in 須逐項查閱測試前提。登入由使用者操作，不在空白 agy profile 探索登入，也不複製憑證或移除既有 deny。
- 用[開發者手動案例](Developer-Manual-Testing.md)核對公開契約。跨輪驗收只在首輪送隨機代號，保留三個 binding 欄位。MCP 有 handle 時取回原任務結果，`-32021` 或權限拒絕要保留在該入口的紀錄裡。中斷後結果未知時，先檢查已有產物與退出事實。
- 要測已安裝的 plugin 或真實 host，記錄該 host 版本、啟動模式及 wire／工具事件。實際操作者在原生表單勾選並確認，才算人工 UI 接受流程通過。STDIO fixture 成功、headless 自動取消與 host 發現工具可分別驗收。[首次設定驗收紀錄](../changes/20261130_mcp_worker_onboarding/ACCEPTANCE.md)
- 自動比對 JSON、模擬模型、檢查 PID 等邏輯應沿用 repo 的測試或驗收 driver。需要執行 worker 產出的程式時先檢閱產物，在任務允許的隔離環境執行。檢驗檔案交付時實際讀取 workspace 的產物。
- 固定答案格式的原生驗收以同一 backend 的 start/resume 成對核對。記下使用的 schema 旗標、原生終態欄位與型別、可信 binding 和受阻位置。[Worker I/O 重跑指令與紀錄](../changes/20261201_worker_io_contract/ACCEPTANCE.md)
- 驗收逐輪 workspace 授權時，使用兩個獨立 checkout、可寫暫存目錄及一個未授權探針路徑。比對 CLI 和 MCP 的 argv、設定、binding 與欄位診斷。記下 native 工具的工作目錄、`TMPDIR`、實際測試命令和退出碼。[Workspace access 重跑指令與紀錄](../changes/20261202_worker_workspace_permissions/ACCEPTANCE.md)

## 回報格式

| 案例／入口 | 環境與版本 | 命令或操作 | 預期與實際結果 | 判定與證據 |
| --- | --- | --- | --- | --- |
| 例如 CLI → MCP resume | commit、host 版本、worker 版本、fixture／loopback／已登入原生 | 首輪與追問，略去敏感內容 | 比對代號、全文、binding 與退出碼 | 通過／失敗／受阻／未測，附本次 artifact 或測試名稱 |

另列測試通過、失敗與跳過數。失敗或受阻時指出是哪一層（安裝、探索、權限、派工、取回或交付內容），以及已取得的具體診斷。若修正過實作，附修前重現與修後重跑結果。

## 完整原生回歸（不接受跳過）

要驗收所有案例，不能只跑上面的 fixture 回歸。先準備已安裝的三家 CLI、已登入的專用 agy profile、可複製的 uv Python runtime、可啟動的 Chromium，以及由本次 wheel 安裝的獨立 venv。測試環境需允許 loopback 監聽與原生 sandbox。原生 runtime 案例會使用已設定帳號的模型額度，其餘原生案例使用測試 profile 與本機模型替身。

設定下列環境變數後執行完整 suite，保存 JUnit XML，確認 `failures`、`errors`、`skipped` 都為零。路徑需依本機安裝調整；wheel 安裝應與本次待驗證的原始碼一致。

```sh
DRY_WORKER_TEST_NATIVE_CLAUDE=1 DRY_WORKER_TEST_NATIVE_CODEX=1 \
DRY_WORKER_TEST_NATIVE_AGY=1 DRY_WORKER_TEST_NATIVE_IO=1 \
DRY_WORKER_TEST_BROWSER_NATIVE=codex,claude,agy DRY_WORKER_TEST_HOST_BROWSER=1 \
DRY_WORKER_TEST_AGY_RUNTIME='<uv Python 安裝目錄>' \
DRY_WORKER_TEST_BROWSER_EXECUTABLE='<Chromium 執行檔>' \
DRY_WORKER_TEST_WHEEL_VENV='<獨立 wheel venv>' \
DRY_WORKER_TEST_SKILLS_WHEEL='<獨立 wheel venv>/bin/dry-worker' \
  uv run --no-sync pytest -q --junitxml=/tmp/drydock-full.xml
```
