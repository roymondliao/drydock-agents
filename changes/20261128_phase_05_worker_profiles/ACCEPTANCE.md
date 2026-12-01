# Phase 5 驗收

本次在 `feature/phase-05-worker-profiles` 實作。三個 backend 的自動化使用暫存 OS 帳號路徑替身、免登入 fixture 或原生離線／loopback 工具。沒有現成的已登入專用 profile，因此未執行正式登入、更新登入或使用公網模型驗收。

## 已觀察的行為

| 情境 | 結果 |
| --- | --- |
| CLI、STDIO MCP 與同一原生 binding | 免登入 fixture 覆蓋三個 backend 各自的 CLI→MCP 與 MCP→CLI，同一對話取得前輪原文、沿用 workspace，從不同啟動 cwd 找到同一個固定 profile。兩次 start 有不同 workspace 與 ID。並行 Claude／agy fixture 各自保持子程序環境。 |
| Claude 原生 loopback | Reviewer 以隔離的 OS 帳號路徑及本機模型服務各跑 CLI→MCP 與 MCP→CLI。兩輪同 ID，第二個模型請求包含首輪隨機代號。專案既有原生 synthetic 測試觀察 workspace 指令、普通 hooks 與 plugin 的載入對照、dry 工具限制，以及專用與日常配置入口。 |
| Codex 原生 loopback | Reviewer 以 Codex 0.172.0 各跑 CLI→MCP 與 MCP→CLI，兩輪同 thread ID，第二個模型請求包含首輪隨機代號。修正 `CODEX_SQLITE_HOME` 後重跑兩個方向，日常 SQLite 目錄為空。套件測試另以原生有效 MCP 列舉、prompt-input 及 app-server 確認選到 worker profile、保留模型／effort、sandbox 與配置，日常全域 AGENTS.md 的標記成功排除。 |
| agy 原生離線 | Reviewer 的 `plugin list` 對照組可見暫存日常 plugin，套用實際 adapter 的 HOME 後不可見。專用 .gemini 的 native deny 仍交由 Phase 4 原生 scope 流程處理。免登入 fixture 驗證 `/permissions` 與 start／resume 共用 HOME、原有 deny 保留。 |
| 過期、缺目錄與存取錯誤 | 免登入 fixture 對 CLI 與 MCP 比對結構化診斷，涵蓋未設、不可存取及三個 backend 的認證失效。Remedy 指向絕對 profile 路徑及 [backend 專節](../../docs/Worker-Profiles.md)。無授權時未換回日常 profile。Reviewer 的 JSON 401 對照通過。Claude 非 JSON 的 `Failed to authenticate. API Error: 401 Error response` 另用 fixture 驗證 CLI／MCP 都回 `authentication_failed` 與 Claude 專節。 |
| 逐輪預設 | Fixture 三個 backend 省略參數時讀 native fixture 的專用預設，明確覆寫有效，後續省略回到原生預設。Codex 的原生 loopback 請求另驗證專用模型與 effort 實際使用。 |

## agy 無控制終端

本機 agy 1.5.19 的原生輔助程式在 stdin 非終端時仍會嘗試開啟控制終端。核對此版本的 native `printmode.interactiveInput`、`openControllingTTY` 與 `waitForAuth` 分支後，以管線及獨立程序 session 執行原生 `-p /permissions` 與 stream-json 入口。兩者均 exit 1 並回 `authentication required`，沒有授權網址、啟動瀏覽器或輸入授權碼訊號。Phase 4 的調查曾從一般 shell 啟動同一查詢並進入登入流程。此處的獨立程序 session 會斷開該控制終端。Fixture 同時驗證子程序是 session leader、三個 FD 都不是 TTY，且無法開啟 `/dev/tty`。測試不送模型 prompt 或任何登入請求。[原生 headless 認證行為](https://antigravity.google/docs/cli/headless/)

## Codex 原生狀態路徑

0.172.0 的 `CODEX_HOME` 指向設定與 native session；`CODEX_SQLITE_HOME` 是獨立 SQLite override。本次只移除繼承的 SQLite selector。原生 `sqlite_home`、`log_dir` 和管理要求仍由 Codex 決定，處理 SQLite 與日誌。另核對 TUI 專用的診斷 log 選項與本案的 `exec`、MCP 前置查詢無關。原生 loopback 的回歸讓日常 `CODEX_HOME` 與 `CODEX_SQLITE_HOME` 各自指向空的合成目錄，派工後都保持空白，專用目錄才產生 SQLite 與 session。[Codex 0.172.0 設定欄位](https://github.com/openai/codex/blob/rust-v0.172.0/codex-rs/config/src/config_toml.rs) · [原生環境變數](https://learn.chatgpt.com/docs/config-file/environment-variables)

## TASK-004 啟用清單與 init

- 現版 PTY fixture 以暫存 OS 帳號與 harness stub 傳送實際方向鍵、空白鍵、Enter 和 Ctrl+C。核對初次多選、空選、Done、磁碟與 env 狀態、缺 PATH 的名稱提示與停用、setup 處理摘要、續接、認證取消與多選中途失敗保留原檔。兩個重疊的 PTY 各自新增和停用，磁碟清單包含兩項變更。
- Codex `skip` 仍可保存後以離線 provider 派工。agy 的 PTY fixture 核對 `acp --login` 精確參數、專用 HOME、無需輸入退出指令、原生權限複查與保存清單。
- Reviewer 獨立以現版 PTY 驗證三選、`env=codex` 時只處理已啟用的 agy 且 inode、mtime 和內容均保持原樣、缺 PATH 項目保留及停用、空選和取消，以及兩個重疊的 `init` 都保留其變更。
- 本次 STDIO MCP fixture 使用同一個長駐 server 建立 Claude session，在另一個 CLI 用 `init` 原子更新清單後，原 server 的清單立即反映變更，Claude 的新首輪與既有 session 續接均回 `backend_disabled`，stub 啟動次數不變。另一個設 env 的 server 可繼續使用 Claude。重新啟用後原 binding 可續接。另驗證無效清單拒絕派工、MCP-only 的私有目錄建立、未登入時非互動診斷、env 不回寫，及 MCP→CLI 續接。
- 前版逐項提示的獨立紀錄。Reviewer 以實際 PTY 跑通預選、重跑、授權失敗與取消保留原檔，以及全部停用後重新啟用。使用隔離的 Codex profile 與臨時 localhost provider，原生 `codex login status` 回報 `Not logged in` 後，選 `skip` 可保存清單，未發出登入請求。由 CLI→MCP、MCP→CLI 各跑兩輪均通過。Reviewer 另驗證兩個 server 的 env 隔離、不回寫、MCP-only 建目錄與跨 CLI 續接。

- Reviewer 在完整回歸中重現 agy 取消測試的競態。MCP 已回報 `cancelled`，測試在子程序離開前就斷言失敗。修正後以 worker 寫出的 PID 確認程序在五秒內退出，目標案例連續八次通過。

現版 checkbox 的獨立回歸共 112 項通過。`test_worker_profiles.py` 19 項通過，其餘 93 項在 Claude、Codex 與 agy 三個 native opt-in 全開時通過。Reviewer 另核對缺 PATH 提示、`Processed workers: agy`、`uv lock --check --offline`、`uv sync --locked --offline --dry-run`，以及 wheel 包含 `init_ui` 和 `prompt-toolkit` 依賴。Ruff、格式檢查及 ty 均通過。

前版逐項提示的回歸為 101 項通過、8 項原生 opt-in 跳過。Reviewer 在該版本開啟三個旗標重跑全套，109 項全部通過（303.93 秒）。互動登入流程用測試替身驗證，真實帳號授權仍待驗收。

```sh
DRY_WORKER_TEST_NATIVE_CLAUDE=0 DRY_WORKER_TEST_NATIVE_CODEX=0 \
  DRY_WORKER_TEST_NATIVE_AGY=0 .venv/bin/python -m pytest -q
.venv/bin/python -m pytest -q tests/integration/test_worker_profiles.py
```

## 重跑命令

從 repo 根目錄執行。以下原生 opt-in 對應 TASK-001 至 TASK-003 的既有驗收，需讓 PATH 找到 Claude Code 2.1.332、Codex 0.172.0、agy 1.5.19，並在允許本機 loopback 的環境執行。agy 用無控制終端的離線拒絕測試。合成政策用 fixture。

```sh
.venv/bin/python -m pytest -q tests/integration/test_worker_profiles.py
DRY_WORKER_TEST_NATIVE_CLAUDE=1 DRY_WORKER_TEST_NATIVE_CODEX=1 \
  DRY_WORKER_TEST_NATIVE_AGY=1 .venv/bin/python -m pytest -q
ruff check src tests plugins
ruff format --check src tests plugins
ty check src tests plugins
git diff --check
```

## 獨立 code review

TASK-001 至 TASK-003 的 code review 在三個原生測試旗標開啟時獨立重跑當時全套 102 項，全部通過。另以本機代理回傳非 JSON 的 HTTP 401，重現 Claude 將認證錯誤回報為一般 worker 失敗。修正後，真實 Claude CLI 的相同案例回傳 `authentication_failed` 與專用目錄的設定指引，新增的 CLI／MCP 回歸案例也通過。Ruff、ty、離線 wheel 建置及模組載入均通過。

## 未驗收範圍

仍待有已初始化的專用 profile 才能驗證三家原生認證持續有效、失效後由使用者更新、實際付費或雲端模型與 agy 完整已登入跨入口續接。未測組織專屬憑證儲存、其他版本或外層 host 的現有權限。已確認的隔離範圍是 harness 個人設定來源。工作目錄內容、OS 憑證庫、組織政策與 shell 工具的外層權限仍依原生機制。

## TASK-005 Worker 模型與推理強度預設

2026-12-01 修訂。使用 CPython 3.14.8、uv 0.12.0、鎖定的 FastMCP 4.2.6／MCP 2.3.0。測試帳號、工作目錄與 harness 替身均在暫存目錄。

| 驗收項目 | 觀察結果 |
| --- | --- |
| 鍵盤選單 | PTY 傳送方向鍵、Enter 和 Ctrl+C。以套件清單選 Claude 的 model／effort，略過保留啟用清單，原生預設移除欄位，取消與替身設定失敗均保留原檔。Codex 可只設定 effort，也可保留手動寫入的快照外 model／effort。 |
| agy 的 reasoning levels | 更換 model 後，只選到新 model 列出的等級，原有不相容 effort 不會沿用。從清單選到 `effort_unknown_models` 後有未知標示。實際快照沒有空陣列，以隔離的套件資源替身補入一筆空陣列，核對畫面標示無可調 effort 並移除舊值。 |
| 發行套件 | 從 sdist 重建 wheel，裝到新 venv。從 repo 外以隔離 Python 經 `importlib.resources` 讀取套件的 `models.toml` 並核對 SHA-256 與來源一致。另從 wheel 安裝環境以 PTY 選取並保存 `claude-fable-5-2`／`high`，PATH 上只有 Claude 替身。wheel 與專案鎖檔沒有 TOML Kit 依賴。 |
| 公開 CLI／MCP | 三個 adapter 的 fixture 核對 start／resume 傳入 argv 的逐欄優先序、快照外的手動設定、原生參數省略和不回寫。長駐 STDIO server 下一輪讀到新偏好，已受理且仍在佇列的 Task 沿用原值。 |
| 保存與並行 | `tomllib` 讀取最新資料，目錄鎖內合併後原子替換。並行 init 修改不同欄位、CLI 停用再啟用、MCP 首次設定都保留其他偏好。換 model 時也會檢查鎖內讀到的最新 effort。以 dotted key、行內表格、巢狀資料、array of tables、日期與 Unicode fixture 驗證無關資料值。註解與排版可在保存時改寫。 |
| 原生驗收 | 實機模型存取與原生接受的 effort 未驗。本輪只用 fixture，未操作真實帳號或登入。 |

從 checkout 根目錄重跑。wheel 測試會從暫存安裝的套件讀取資料。

較早收集的回歸組 **54 passed**。補上鎖內 effort 檢查後，最終選單與保存組 **9 passed**，最終 wheel 測試 **1 passed**。變更檔案的 pre-commit、`uv lock --check --offline` 和 `git diff --check` 通過。

```sh
uv sync --locked
work="$(mktemp -d /tmp/drydock-model-menu.XXXXXXXX)"
uv build --out-dir "$work/dist"
UV_PROJECT_ENVIRONMENT="$work/wheel" uv sync --locked --no-dev --no-install-project
uv pip install --python "$work/wheel/bin/python" --no-deps "$work"/dist/*.whl
env -u DRY_WORKER_TEST_NATIVE_CLAUDE -u DRY_WORKER_TEST_NATIVE_CODEX \
  -u DRY_WORKER_TEST_NATIVE_AGY DRY_WORKER_TEST_SKILLS_WHEEL="$work/wheel/bin/dry-worker" \
  uv run --no-sync pytest -q tests/integration/test_worker_profiles.py \
  tests/integration/test_worker_onboarding.py tests/integration/test_mcp_skills.py \
  tests/unit/test_discovery.py
uv run --no-sync pre-commit run --files $(git diff --name-only) \
  changes/20261128_phase_05_worker_profiles/TASK-005-worker-model-and-effort-defaults.md
uv lock --check
git diff --check
```
