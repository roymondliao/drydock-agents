# Native vs Dry Mode 低階設計

[需求 E1–E10](README.md#驗收條件) · [系統設計](SYSTEM_DESIGN.md) · [驗證紀錄](VALIDATION.md)

2026-12-22 更新，以下為目標介面。TASK-001、002 的 done 僅涵蓋 `7883f18` 的舊版驗收。第一個可展示的成果是離線跑完一對並重算報告。第一個可消耗訂閱的成果是安全檢查通過後，在固定題單中執行一題一家。正式驗收以實際證據為準。

## 開發順序

每列都從使用者動作走到可觀察的結果。依賴表示必須先取得的交付物。三家共用同一套契約，各自登入成功與否不阻擋別家開發。

| 任務 | 直接依賴 | 可展示結果 | 驗收 |
| --- | --- | --- | --- |
| [TASK-001](TASK-001-offline.md) | 無 | 離線執行 Native 與 Dry 替身，JSON 重建單對報告 | E1、E6 |
| [TASK-002](TASK-002-plan.md) | TASK-001 | 以凍結題單預覽 90 筆或單一配對 | E2 |
| [TASK-003](TASK-003-terminal.md) | TASK-002 | 在 Harbor 跑完一對無密鑰的 Terminal-Bench，看到原題分數與清理結果 | E3、E9 |
| [TASK-010](TASK-010-tests-ci.md) | TASK-003 | evaluation 自己的 `tests/`（pytest）、CI 測試 job，執行資料統一到 `evaluation/.eval-run/` | E1 |
| [TASK-004](TASK-004-claude.md) | TASK-010 | S1：Claude Code 在 `polyglot-c-py` 從登入、真實配對、原題驗收到報告一列 | E3、E4、E5 |
| [TASK-011](TASK-011-suite-names.md) | TASK-004 | suite 改為資料集全名（如 `terminal-bench-2.1`），題目取得方式由 manifest 宣告 | E2 |
| [TASK-005](TASK-005-codex.md) | TASK-011 | S2：Codex 接上同一條路徑，報告新增一列 | E3、E4、E5 |
| [TASK-006](TASK-006-agy.md) | TASK-011 | S3：agy 接上同一條路徑，或記錄登入不可攜的受阻原因 | E3、E4、E5 |
| [TASK-007](TASK-007-schedule.md) | TASK-011 | S4：依序跑完整題單、中斷續跑、額度用完時停止，部分報告可重建；SQLite 暫緩 | E7、E10 |
| [TASK-012](TASK-012-parallel-harnesses.md) | TASK-007 | 不同 harness 的批次可同時執行，全機最多兩個 trial，並記錄重疊 | E10 |
| [TASK-008](TASK-008-humaneval.md) | TASK-011 | S5：HumanEval adapter 接上同一條路徑，報告新增題庫分組 | E3、E9 |
| [TASK-009](TASK-009-report.md) | TASK-007、TASK-008 | S6：完整 45 對與六組比較、驗收清單 | E5、E6、E7、E8、E10 |

TASK-001 至 003 是先完成的共用基礎。之後改採 vertical slice：每一片都從使用者動作走到真實結果，先讓一家、一題完整跑通（S1），再在同一條路徑上加家（S2、S3）、加題（S4）、加題庫（S5），最後整合（S6）。問題在當片暴露，不累積到最後。S2、S3、S4、S5 都只依賴 S1 與 TASK-011 的題庫命名，可分開開發。共用檔案由 S1 先交付介面，後續優先新增獨立模組。合併時重跑上游案例。

## 派工與交接

- 範圍限 `evaluation/` 和本需求的驗證紀錄。根目錄產品 CLI、MCP、依賴及權限規則維持原狀。程式基準為 `7883f18`。[掛載實驗](VALIDATION.md#runtime-掛載驗證) 在暫存目錄進行，尚未交付可重建的 Runtime Dockerfile。後續從已驗收的上游 revision 開始。
- 下文模組相對於 `evaluation/src/drydock_eval/`。各任務交付 `evaluation/tests/unit/test_<name>.py` 與操作說明，採標準庫 unittest，由 pytest 執行。從 `evaluation/` 執行任務所列指令。離線測試用暫存根目錄、固定時鐘及替身，禁止讀取真實 profile、呼叫網路或自動拉取映像。
- 主 agent 以 dry-worker 將每個 TASK 派給 worker，並負責 review。worker 只修改 checkout 內的 `evaluation/` 與本需求文件，且只執行派工時指定的單一離線測試命令。Docker 建置與驗收、需要網路的下載、`pre-commit`、git 操作及 commit 都由主 agent 執行。每個 TASK 一個 commit。
- 主 agent 從 repo 根目錄以 `.venv/bin/pre-commit run --files <本次變更檔案>` 檢查，涵蓋 evaluation 專用 ty。回報 revision、變更範圍、可重播命令、預期與實際結果、未驗證項及下一任務可依賴的輸出。驗證紀錄只留去識別證據。
- 離線、無密鑰 Docker、真實登入、正式模型四級分列。測試及 CI 禁止自動升級。受阻路徑可驗收其防護行為，不能抵銷未跑的正向案例。任務完成與整體 E1–E10 放行分別追蹤。

## 操作入口

[現有操作](../../evaluation/README.md) 使用 `uv run --locked python -m drydock_eval`，`run --fixture` 用於離線演練，`run --live` 一次執行題單內的一對。下表是 CLI 提案。正式命令的預設行為改變前須更新 help、文件、測試和 console script。舊測試旗標不得誤觸正式評測。

| 命令 | 職責 |
| --- | --- |
| `init --harness H` | 由使用者執行：建立 `~/.drydock-eval/<backend>/`（`0700`），以一次性登入容器啟動該家原生 OAuth，登入後顯示登入狀態，容器即刪。不自動驗證或切換登入資料，不派模型任務 |
| `init --harness H --check` | 由使用者執行：以新容器唯讀掛入該目錄、複製到 tmpfs，顯示登入狀態（是否登入、登入方式、訂閱類型，不含 email），由使用者判斷是否正確。不寫回、不派模型任務 |
| `doctor [--harness H]` | 回報掛載、工具、隔離及登入，逐項標明未知原因 |
| `plan` | 離線列出新批次的題數、配對、最多新增 trial、待檢及受阻原因，不建立正式批次 |
| `run [--name NAME]` | 自動建立唯一 ID，可指定名稱。預覽選取範圍與訂閱消耗風險，確認後才派工。新批次以完整配對選取 |
| `list / status ID` | 列出批次或顯示狀態、待回收項及下一步，可選 `--watch` |
| `resume ID` | 先執行不耗額度的恢復步驟，再列出未啟動工作。沿用已凍結條件，允許從同一題單選取其他配對 |
| `rerun ID --dataset D --task T --harness H --mode M` | 明選已結案試次，確認額外消耗後追加新 attempt，原始成績保留 |
| `report ID [--format FORMAT]` | 離線讀取結果紀錄，按需顯示或匯出 Markdown、CSV、JSON，禁止補跑 |
| `smoke --offline / --docker` | 分別驗證替身與無密鑰容器，結果與正式資料分組 |

`init`、`smoke`、`run` 的 `--runtime` 為選填，預設為目前版本的 amd64 Runtime tag。

`plan/run` 共用 `--dataset`、`--task`（連同題庫）、`--harness` 與 `--config`。未指定時使用已設定的題單與 harness。續跑禁止改變實驗條件。`--yes` 只略過已選範圍的互動確認，不略過安全預檢。未提供明確確認的非互動付費派工應退出。退出碼 0 為執行完畢（含試題未通過），2 為選取或設定無效，3 為受阻、延後、未知或環境失敗，130 為使用者中斷。

## 題單和計畫

題單 schema 2 的 `suites` 依順序列出題庫全名，只允許小寫英文字母、數字、句點和連字號。`acquisition` 為 `registry` 時記錄 Harbor 資料集參照與 revision，為 `adapter` 時記錄上游網址、壓縮檔 SHA-256 和 adapter 版本。每列的 `suite` 必須已宣告。用 `plan --campaign preview --suite terminal-bench-2.1` 篩選題庫。配對 ID 以全名開頭，雜湊包含全名和版本。

題目準備不新增 evaluation 子命令。Terminal-Bench 用 `harbor download`，HumanEval 執行 adapter 的 `run_adapter.py` 產生 task 目錄，轉換後以 `harbor lint` 檢查寫法。官方題目原樣使用，不跑 lint，派工前也不跑。`plan` 與 `run` 只核對本機 task 目錄的 digest 與題單一致。

`manifest.py` 讀取版本化的 `evaluation/manifests/v1.json`。只保存選題規則、排除原因、題庫內連續序號、題號、task 參照（Harbor task digest；HumanEval 另含來源 commit、資料校驗值與 adapter 版本）、平台及同時容器峰值。映像、CPU、記憶體、磁碟、網路、時限與 verifier 從該題的 `task.toml` 讀取，題單不重複記錄。未知需求列入阻擋原因。HumanEval 只發送原 prompt 和統一交付指示，測試與參考解分開保存。

`plan.py` 分頁讀取題單。每個題庫從 1 起算，依 `(ordinal - 1) % 3` 左移 Claude、Codex、agy。先排 pair，再在每對內依奇數 Native 優先、偶數 Dry 優先產生兩個 TrialSpec。保留原題序後才篩選。全題單固定，首次只選單對仍能在同一批次續跑其他配對。v1 完成兩筆後全選最多新增 88 筆。

## 容器與執行契約

### 準備與掛載

1. 由題單項目與本機 Harbor task 目錄組成 `PreparedTask`，含 task digest、本機路徑、題目映像 digest、平台、交付路徑、verifier、網路及資源峰值。資源與時限來自 `task.toml`。`terminal.py` 依選中題號處理，移除固定取 `tasks[0]` 的限制。題單的 tag 須解析成不可變引用。不得修改官方服務、工作目錄、使用者或判分。
2. `images.py` 將舊 Hybrid 建置改為解析 `RuntimeSpec`。建置輸入限三家 Linux CLI 的版本及校驗值、Python 和相依套件、Drydock wheel、計時器、啟動腳本、平台及 ABI。取得方式依 [Runtime 內容](SYSTEM_DESIGN.md#共用-runtime-image-mount)：Claude Code 與 Codex 用官方安裝腳本並固定版本，agy 用固定版本的 GitHub release，Python 用 `uv python install`。版本、下載網址與 sha256 寫在 evaluation 內的版本清單，由 `RuntimeSpec` 讀取並納入 Runtime 的鍵。禁止以整個 repo 或 HOME 為建置內容。映像 tag 為 `drydock-eval:<evaluation 版本>-<arch>`，版本取自 `evaluation/pyproject.toml`，例如 `drydock-eval:0.1.0-amd64`。建置一律執行 `docker build`：內容未變時沿用快取，內容改變時 tag 指向新映像。只有更換 CLI 版本等需要區分世代時才提升版本。tag 只是方便輸入的名稱，邊界紀錄、配對與結果一律記錄解析後的不可變 digest，不以 tag 判斷 Runtime 是否相同。
3. Runtime 映像根目錄下的 `bin/`、`python/`、`deps/`、`measurement/` 掛至 `/opt/drydock-eval`。檢查目標路徑不遮蔽題目內容。工具以絕對路徑或命令專用 PATH 啟動。必要時以私有 wrapper 指定對應 loader 與函式庫，避免改寫原題和 verifier 的搜尋路徑。
4. `doctor` 先以無密鑰試掛載檢查 Docker backend、Compose、平台及可執行性。以 `--version`、`dry-worker --help` 和 `dry-worker backends --json` 核對實際版本與功能，並以校驗值驗證計時工具。失敗回報 `image_mount_unsupported`、`runtime_incompatible` 或 `capability_unsupported`，不得默默回退到其他執行方式。

以下為 Harbor 0.29.0 的預定接線。`runtime_ref` 使用含 repository 和 digest 的固定引用。`prepared.path` 對應已核對的題目環境，CLI 以何種模式啟動由 Agent 決定。

```python
from harbor.models.trial.config import AgentConfig, EnvironmentConfig, TaskConfig, TrialConfig
from harbor.trial.trial import Trial

environment = EnvironmentConfig(
    delete=True,
    mounts=[{
        "type": "image",
        "source": runtime_ref,
        "target": "/opt/drydock-eval",
        "read_only": True,
    }],
)
config = TrialConfig(
    task=TaskConfig(path=prepared.path),
    trial_name=execution_id,
    trials_dir=private_runtime_dir,
    environment=environment,
    agent=AgentConfig(import_path=agent_path, model_name=model, kwargs=agent_kwargs),
)
trial = await Trial.create(config)
for event, callback in callbacks.items():
    trial.add_hook(event, callback)
result = await trial.run()
```

### 派工與驗收

- 兩模式均在 `install` 檢查實際容器 ID、Task 映像身分與 Runtime 掛載的類型、來源、目的地和 `RW=false`。比對相同平台的已解析映像，區分 registry manifest digest、平台子映像及容器實際 image ID，不能將不同種類的 ID 直接比較。無法核對則先停止。
- `agent.py` 的 NativeAgent 執行原生 CLI，DryModeAgent 用 JSON stdin 呼叫 `dry-worker start`。兩者共用容器內單調計時器與任務時限。Drydock 每輪預設限時 900 秒，會讓時限較長的題目提早結束，因此 DryModeAgent 固定傳入 `--timeout-s 14400`，高於所有題目時限，兩模式都由 Harbor 依題目時限中止。兩者對 stdin 傳入相同的題目和同一句路徑說明。各家 backend 定義宣告 Dry 是否帶 `--worktree`（Codex 不帶，Claude Code 與 agy 暫時帶）及 Native 輸出格式（Codex 為 JSONL），`agent.py` 不寫死。核對 `--worktree` 授權（有帶時）、實際 cwd、工具版本、模型及 effort。逾時清理程序群組，環境故障與驗證器逾時另列。
- HumanEval 改為依 [Harbor Adapters](https://github.com/harbor-framework/adapters) 目錄慣例的 adapter，範本參考 evoeval。產生 `instruction.md`、`task.toml`、`environment/`、`tests/test.sh` 與只供 oracle 的 `solution/solve.sh`。答案為原樣 UTF-8 的 `/app/completion.py`，不擷取 Markdown、不重排縮排、不自動修補。評分在同一容器內、agent 清理後執行，規則見 [TASK-008](TASK-008-humaneval.md)。不得在 Host 執行生成內容。
- 完成後核對實際 reward，再移除執行資源。共用環境的 verifier 必須證明任務與測試均無法讀取認證。獨立 verifier 只允許原題宣告的交付資料。回收失敗保留租約並停止受影響的派工。

## 訂閱放行條件

`doctor.py` 與 run 共用預檢。`backends/<harness>.py` 按[各家策略](SYSTEM_DESIGN.md#各家策略)提供實作。檢查結果按 harness、模式、Task 與 Runtime digest、CLI 版本、隔離策略與來源別名記錄。每次啟動重新確認，舊版結果不可沿用。

- 版本與功能支援由 Drydock 決定。evaluation 不保存版本白名單，`backends/<harness>.py` 不判斷 CLI 版本。在同一 Runtime 的容器內執行 `dry-worker backends --json`，取該家的 `available`、`version` 及 `feature_support.workspace_access`。Dry 證據的 `cli_version` 取自同一輸出的 `version`。
- `available` 為 true 才放行該 pair。Dry 帶 `--worktree` 的那幾家，`workspace_access` 也須為 true；不帶的（Codex）略過此欄位。檢查的欄位為 false 時回報 `dry:capability_unsupported:<欄位>`。取不到輸出、無法解析、缺該家或檢查的欄位不是布林值時回報 `dry:capability_unknown`。輸出的 `version` 與 Dry 證據的 `cli_version` 不同時回報 `dry:capability_version_mismatch`。任一情況兩模式都不送模型，避免 Native 先耗額度後 Dry 才被拒。
- `cli_version` 仍列在兩模式比對的 `PARITY_FIELDS`，用來保證兩邊使用同一個 CLI，不代表支援判斷。Drydock 在派工時的其他檢查（例如 agy Web hook）照常生效，失敗依實際結果記錄。
- Codex 另在 `backends/codex.py` 的 `check_mode` 檢查實際生效的 sandbox 絕對值，不只比較兩邊是否相同。計時外，兩模式各以自己的 `CODEX_HOME`、cwd 與參數（Dry 含 Drydock 加的 `-c` 設定）啟動 `codex app-server`，讀 `config/read`（帶 `includeLayers`）與 `thread/start` 回報的 sandbox，作法同 [workspace_access.py](../../src/drydock_agents/adapters/codex/workspace_access.py) 的 `_baseline`。sandbox 不是 full access 回報 `<mode>:sandbox_unexpected`，讀不到回報 `<mode>:sandbox_unknown`，載入題目目錄的 `.codex/` 設定層回報 `<mode>:project_config_loaded`，`web_search` 不是 disabled 回報 `<mode>:web_search_enabled`。0.179.0 的實際回傳字串先記錄再寫入檢查。這是派工前的預檢，不是該次 `exec` 的直接證據。

- Agent 階段的命令讀得到憑證是已接受的限制，不列為放行條件。原題的 verifier 是固定腳本，不會讀憑證；驗收前的處理是防 Agent 留下的程序與副本。放行分兩層，任一項未通過回傳 `blocked:credential_isolation`：
  1. 一次性邊界檢查：該 Runtime 與平台已以假憑證通過並記錄 [一次性證明](SYSTEM_DESIGN.md#每輪的安全檢查)（升權、封包 mark、偽造 SNI、未列主機、隔離反例、故障後清理、映像與可寫層殘留）。沒有紀錄或紀錄與目前 Runtime digest、Harbor 版本、安全設定不符時不放行。
  2. 每輪設定：`docker inspect` 核對 agent 帳號非 root、`no-new-privileges`、無 capability、`network_mode = "allowlist"`、`/home/agent` 為 tmpfs、沒有 bind mount、image 掛載 RW=false。`allowed_hosts` 是該家 harness 的主機清單加上題目說明需要的主機，皆為精確主機名稱；harness 主機清單依 CLI 版本實測後固定在 evaluation 設定中，並納入設定指紋。v1 題目的說明都不需要網路，所以 Agent 階段只有 harness 主機。
  3. 每輪驗收前：結束 agent 帳號的所有程序並刪除 `/home/agent`，確認沒有該帳號的程序才開始驗收。驗收階段沿用原題 `task.toml` 的網路設定。
  4. 每輪結束後：掃描 Harbor 複製到 Host 的 trial 目錄（含 verifier、agent 與 artifacts）與本地紀錄，不得有憑證內容。DNS 夾帶是已接受的殘餘風險，不列入檢查。
- 授權由使用者負責，因此 `init` 只由使用者觸發：建立 `~/.drydock-eval/<backend>/`，以 Runtime 唯讀掛入、非 root、`no-new-privileges`、不加 capability 的一次性登入容器執行該家原生登入，只把該目錄可寫掛入，結束即刪除容器，最後顯示登入狀態供使用者判斷。登入後由使用者執行 `init --harness H --check` 確認：以新容器唯讀掛入、複製到 tmpfs 再顯示登入狀態，和 trial 使用登入資料的方式相同。`init` 不自動驗證、不切換或合併登入資料。trial 從該目錄複製登入資料；不存在時提示先執行 `init`，不送模型。Trial 內的更新在私有 tmpfs 進行，結束時依 [容器內的 profile](SYSTEM_DESIGN.md#容器內的-profile) 檢查後只寫回登入檔。容器只傳入評測需要的環境變數，不帶 API Key，因此不會改走付費 API；登入失效時該次記為失敗並保留原因。不得將 token 放入 argv、Docker 設定、映像或正式紀錄。
- 若隔離需要新增容器，納入峰值。原題工具語意或權限受影響時停止。現有 PoC 未證明任何一家能滿足此條件。只有針對該家驗證通過後才能啟用 live。

## SQLite 持久化（暫緩）

第一版以 JSON 紀錄保存，見 [結果保存與重跑](SYSTEM_DESIGN.md#結果保存與重跑)。以下設計尚未實作，需要跨批次查詢時再採用。評測版本以 `evaluation/pyproject.toml` 的 version 為準，不記 git commit。

`store.py` 以 Python `sqlite3` 管理 `evaluation/.eval-run/evaluation.db`，目錄配置見 [結果保存與重跑](SYSTEM_DESIGN.md#結果保存與重跑)。同一 checkout 的所有程序共用；跨 checkout 的 Docker 占用由預約前查詢 evaluation 標籤的容器擋下。檔案與父目錄限本人存取，啟用外鍵、明確 schema 版本與有界鎖等待。資料庫忙碌或寫入失敗時停止新派工，禁止繞過租約直接呼叫模型。舊版 JSON 結果保留為歷史紀錄，不推斷為新批次的可續跑狀態。

| 資料 | 必要欄位與約束 |
| --- | --- |
| campaigns | ID、名稱、狀態、建立時間、執行種類、設定快照與指紋、題單校驗值、評測版本 |
| campaign_tasks | 批次、題庫版本、題號、revision、順序、來源與驗證雜湊、adapter 版本、資源需求。相同批次與題庫內題號唯一 |
| pairs | `UNIQUE(campaign_task_id, harness)`。固定 Task、Runtime 與適用的 verifier digest、平台、兩模式設定及指紋 |
| trials | `UNIQUE(pair_id, mode)`。保存優先序及未啟動時的 pending、blocked、deferred 原因 |
| attempts | `execution_id` 主鍵，`UNIQUE(trial_id, attempt_number)`。準備階段 attempt_number 為 NULL，送出前才分配。另存階段、派工意圖、起訖、結果、回收狀態。每個 trial 最多一個未結案 attempt |
| metrics | 每次嘗試一筆原始量測，欄位見下節。衍生值及分組摘要查詢時計算 |
| leases | owner 識別、execution ID、來源別名、CPU、記憶體、磁碟、容器峰值、實際容器與 Compose 識別。支援一對多容器，確認清理後刪除 |

## 識別與恢復

`campaign.py` 對固定順序的非敏感設定序列化後取 SHA-256。納入題單與轉換版本、兩份映像身分、平台、CLI、Drydock、Harbor、evaluation 版本、模型與 effort、網路、工具、資源、時限、兩模式 profile 配置版本、來源邏輯 ID 和排程。排除秘密與其雜湊、選取篩選器、時間、容器 ID。初次執行鎖定配對指紋，漂移要求另開批次。每次保留前產生 execution ID，沿用至 Harbor trial_name、租約及容器對照。

| 事件或邊界 | SQLite 更新及可恢復行為 |
| --- | --- |
| 取得租約、`START`、`ENVIRONMENT_START` | reserved → preparing。尚未派送時可安全中止，確認無殘留後回到 pending，不占首次正式序號 |
| `AGENT_START` | 進入 dispatching。此事件早於真正 CLI 呼叫。再次檢查停止旗標與必要條件 |
| 自訂 Agent 即將啟動 CLI | 與 Ctrl+C 停派共用交易邊界。先提交 running、正式嘗試序號及派送意圖再啟動，提交失敗不得送出。此後中斷視為可能已計費 |
| `AGENT_END` | 保存有效耗時及 token。此事件也在例外時觸發，依實際 Agent 結果決定是否進入驗收 |
| `VERIFICATION_START` | verifying。可信產物齊備且原題允許時，恢復可僅重做驗收 |
| `END` 或外層例外處理 | 保存已知結果、分數、失敗階段和原因碼。核對回收後才釋放租約。`CANCEL` 單獨不能證明未派送 |

Callback 依 execution ID 與合法前置階段做條件更新，重複事件無副作用，過期事件不可使進度倒退。Ctrl+C 先將批次設為 draining，再取消未送出工作。running、Agent 已完成待驗收、verifying、finalizing 依原時限收尾，禁止直接取消整個事件迴圈。落盤後標 paused。

異常重啟先核對資料庫中的 owner、租約與 Docker 容器身分。禁止單憑 PID 消失就釋放。已回收且能證明未派送者可再排入，已派送但結果無法確認者落為 unknown，確認清理後可明確追加 #2。保留成功、失敗、限流與未知的 #1，主報告不以 #2 補缺。僅從已核對身分的暫存證據提取允許欄位，完成後清除。外部服務與 SQLite 無共同交易，保障範圍是避免自動重送。

## 量測與離線報告

`measure.py` 計時從容器內即將啟動 CLI 至程序結束且輸出讀完，保存 `elapsed_ns`。`report.py` 僅讀白名單欄位。每筆除識別及清理資訊外至少包含以下資料。

| 欄位 | 寫入與判讀 |
| --- | --- |
| `order, started_at, ended_at, queue_ns, overlaps` | UTC 起訖供稽核。環境建置、登入、驗證另計，不能以 Host 時差推算 CLI 耗時。 |
| `task_digest, runtime_digest, platform, model, effort, versions, configured, observed` | 保存實值或未知原因，對照 pair 設定。只保存配置摘要，不保存實際 prompt。 |
| `outcome, stage, reason_code, exit_code, reward, verified` | `passed / failed_verification / failed_execution / timeout` 進品質分母。`infra_error / rate_limited / unknown / cancelled` 及未啟動項分列。驗證器故障屬 infra_error。CLI 完成不等於 passed。 |
| `usage.input, cached, output, scope, precision, source, missing_reason` | 按[各家用量口徑](SYSTEM_DESIGN.md#計算口徑)正規化，來源分 round 或全新單輪 session。負值、快取超界或未知欄位只排除受影響指標及其衍生值。缺值用 null。 |

按批次、harness、題庫分組。雙側都可判定才列雙通過、單通過或雙失敗，其餘列不完整。每項效能指標只取雙通過、同條件且該項皆有效的配對。未快取為 input 減 cached，總量為 input 加 output。列樣本數、兩側總和，不列中位數或較省的題數。逐題比例為 `100 × (D − N) / N`，N 為 0 僅略過比例。先計算再顯示時取兩位小數。報告按固定題序、harness、模式與序號輸出，避免使用當下時間，重算須逐位元相同。

固定案例中，三題時間為 (10, 8)、(20, 30)、(0, 1) 秒。兩組總和為 30 和 39 秒，逐題差異為 −20%、+50%，第三題留空。若再加一題只有 Native 通過，時間樣本數仍為 3，品質分母各為 4（假設 Dry 驗收失敗）。若另一題限流，另列且不增加該模式分母。

### 合併報告與匯出

一個批次只含一家 harness 的一組設定，最終報告由多個批次合併。合併只把各批次的分組並列，配對仍限同一批次。

| 指令（省略 `uv run --locked python -m drydock_eval`） | 結果 |
| --- | --- |
| `report --campaign A` | 維持現狀：重建 `<results>/A/report.md`，內容格式不變 |
| `report --campaign A --campaign B` | 合併的 Markdown，寫到 stdout |
| 加上 `--format markdown\|json\|csv` | 指定格式，單一或多個批次皆可。單一批次明確指定 `--format markdown` 時輸出合併版格式 |
| 加上 `--output FILE` | 改寫到檔案（原子寫入），stdout 只顯示路徑。父目錄須已存在，不變更其權限，不寫入 `~/.drydock-eval`，也不覆寫 symlink |

**拒絕合併**（exit 2，不輸出部分結果，在 stderr 說明是哪個批次或組合衝突）：批次名稱重複、`run_kind` 不同、`evaluation_version` 或 `manifest_sha256` 不同（含一方缺少），以及同一個 harness × 題庫出現在兩個批次。後者無法判斷以哪個批次為準，不自動挑選或相加。各家的模型和 effort 可以不同，必須逐家列出。

**資料模型**。三種格式都由同一份彙整資料產生，不各自計算。

- `settings`：每批次一筆，含批次名稱、harness、模型、effort、CLI 版本、evaluation 版本、受阻原因、Runtime digest（依平台可能有多個，去重排序）。
- `coverage`：固定列出題單的六個 harness × 題庫組合，各含 `recorded / blocked / deferred / unknown / pending` 的試次數與額外重跑數。沒有批次的組合全數列為 `pending`，不省略。
- `groups`：每個有紀錄的 harness × 題庫一筆，另加每家一筆 `suite = "all"` 彙總兩個題庫。內容為既有 `GroupSummary` 的欄位，每項指標再加上兩側總和 `native_total / dry_total`。只計雙通過且兩側皆有值的配對。`all` 由配對重新計算。
- `trials`：每次嘗試一筆，`primary` 標示是否為計分的那一次。只輸出白名單欄位：批次、harness、題庫、題號、模式、嘗試序號、`primary`、模型、effort、實際模型、結果、`reason_code`、reward、秒數、六項用量（input、cached、uncached、cache_creation、output、total）、缺值原因、`permission_denials`、`overlaps`、`cleaned`、UTC 起訖。

**格式**。JSON 為上述四個鍵加 `schema_version` 與 `run_kind`，缺值為 `null`。CSV 只含 `trials`，缺值為空欄位，`overlaps` 以 `;` 連接，文字欄位若以 `=`、`+`、`-`、`@` 開頭則前置 `'`，避免試算表當成公式。Markdown 依序為設定、覆蓋、總覽（每家一列：通過率，以及未快取輸入、輸出、時間三項的總和與差異百分比，沒有結果的家也列出）、各項指標（另列快取、輸入與總量，標示為參考）、分題庫摘要、逐題明細（每題一列，三項主要指標的 Native 與 Dry 並排）、重跑紀錄與判讀限制。差異一律為 Dry 減 Native，負值代表 Dry 用得較少。

**判讀限制**固定寫入 Markdown：每題每模式只計一次嘗試，單題差異不能下結論。兩種模式都使用乾淨 profile，數字代表經由 Drydock 的影響，不代表相對日常設定的節省。結果只代表選定的題目，換一批題目，差異幅度可能不同。各家的模型和 effort 不同，不能跨家比較總量。快取、輸入與總量只供參考。時間總和易受少數長題影響，應與逐題結果一併判讀。
