# Native vs Dry Mode 低階設計

[需求 E1–E10](README.md#驗收條件) · [系統設計](SYSTEM_DESIGN.md) · [驗證紀錄](VALIDATION.md)

本文件定義待實作的介面。第一個可展示的成果是離線跑完一對並重算報告。第一個可消耗訂閱的成果是安全檢查通過後，在固定題單中執行一題一家。正式驗收以實際證據為準。

## 開發順序

每列都從使用者動作走到可觀察的結果。依賴表示必須先取得的交付物。三家共用同一套契約，各自登入成功與否不阻擋別家開發。

| 任務 | 直接依賴 | 可展示結果 | 驗收 |
| --- | --- | --- | --- |
| [TASK-001](TASK-001-offline.md) | 無 | 離線執行 Native 與 Dry 替身，JSON 重建單對報告 | E1、E6 |
| [TASK-002](TASK-002-plan.md) | TASK-001 | 以凍結題單預覽 90 筆或單一配對 | E2 |
| [TASK-003](TASK-003-terminal.md) | TASK-002 | 在 Harbor 跑完一對無密鑰的 Terminal-Bench，看到原題分數與清理結果 | E3、E9 |
| [TASK-004](TASK-004-humaneval.md) | TASK-003 | 用同一入口交付 HumanEval completion 並在隔離環境判分 | E3、E9 |
| [TASK-005](TASK-005-schedule.md) | TASK-003 | 模擬三家雙槽補位、限流、中斷與續跑，重建部分報告 | E7、E10 |
| [TASK-006](TASK-006-claude.md) | TASK-004、TASK-005 | Claude Code 從訂閱檢查到兩題庫配對或具體受阻紀錄 | E3、E4、E5 |
| [TASK-007](TASK-007-codex.md) | TASK-006 | Codex 以專用認證重走同一流程，驗證 session 用量 | E3、E4、E5 |
| [TASK-008](TASK-008-agy.md) | TASK-006 | agy 驗證 Linux 登入可攜性，輸出配對或受阻證據 | E3、E4、E5 |
| [TASK-009](TASK-009-report.md) | TASK-007、TASK-008 | 從部分或完整批次重建六組比較及驗收清單 | E5、E6、E7、E8、E10 |

TASK-004、005 可分開開發。TASK-006 交付共用的訂閱檢查入口和 Claude 實作後，007、008 可分開開發。共用檔案由相應任務先交付介面，後續優先新增獨立模組。合併時重跑上游案例。

## 派工與交接

- 範圍限 `evaluation/` 和本需求的驗證紀錄。根目錄產品 CLI、MCP、依賴及權限規則維持原狀。現有本地 PoC 尚未隨文件提交，首次派工須取得這些檔案或依 TASK-001 重建最小行為。後續從已驗收的上游 revision 開始。
- 下文模組相對於 `evaluation/src/drydock_eval/`。各任務交付 `evaluation/checks/check_<name>.py` 與操作說明，採標準庫 unittest。從 `evaluation/` 執行任務所列指令。離線測試用暫存根目錄、固定時鐘及替身，禁止讀取真實 profile、呼叫網路或自動拉取映像。
- 從 repo 根目錄以 `.venv/bin/pre-commit run --files <本次變更檔案>` 檢查，涵蓋 evaluation 專用 ty。回報 revision、變更範圍、可重播命令、預期與實際結果、未驗證項及下一任務可依賴的輸出。驗證紀錄只留去識別證據。
- 離線、無密鑰 Docker、真實登入、正式模型四級分列。測試及 CI 禁止自動升級。受阻路徑可驗收其防護行為，不能抵銷未跑的正向案例。任務完成與整體 E1–E10 放行分別追蹤。

## 操作入口

由 `__main__.py` 提供 `uv run --locked python -m drydock_eval`。下列為預定操作，從 `evaluation/` 執行。所有 run 都需要 `--campaign`。首行只列計畫，第二行只驗證登入條件，第三行才會消耗訂閱。範例的題號須取自題單。

```sh
uv run --locked python -m drydock_eval plan --campaign pilot
uv run --locked python -m drydock_eval doctor --harness claude
uv run --locked python -m drydock_eval run --campaign pilot --suite terminal --task "$TASK_ID" --harness claude --live
uv run --locked python -m drydock_eval report --campaign pilot
```

| 操作 | 行為與輸出 |
| --- | --- |
| `plan` | 離線讀題單、設定與現有批次。列出選中配對、各模式狀態、已啟動數、待檢查與最多新增 trial 數。未檢查不宣稱可執行。 |
| `doctor --harness H` | 只檢查指定家，先查本地能力及隔離證據，再於可信環境驗證訂閱，不送模型提示。缺少登入時給出該家獨立登入指引。 |
| `run` | 明選 `--fixture`（純離線）、`--sandbox`（Docker 替身）或 `--live`，缺少或互斥時拒絕。後兩者消耗容器額度。正式初跑及續跑需指定單題單家或明選 `--all-selected`，先列預覽。重跑的範圍由 PAIR_ID 和模式指定。 |
| `run --resume` | 只接續既有批次。啟動過的項目即使失敗也跳過。已有批次的一般 run 拒絕寫入，提示改用 resume。 |
| `run --rerun PAIR_ID --mode MODE`（native 或 dry） | 限既有批次內已啟動且已回收的一筆，與 resume 互斥。顯示額外消耗，結果只進附錄。 |
| `report` | 僅讀指定批次的 JSON，輸出每題及總表。拒絕缺少批次、未知 schema 或互相衝突的紀錄，不依賴 Docker、登入或網路。 |

`plan/run` 共用 `--suite terminal|humaneval`、`--task`（須連同題庫）、`--harness claude|codex|agy` 和 `--slots 1|2`。新批次預設 2，續跑沿用已保存的設定。拒絕空選、未知值和不合法路徑。批次名稱限英數、底線與連字號。退出碼 0 表示命令完成，包含有效的驗收失敗，2 表示輸入或設定無效，3 表示有受阻、延後、未知或環境失敗，130 表示中斷。部分結果仍可報告。

## 題單和計畫

`manifest.py` 讀取版本化的 `evaluation/manifests/v1.json`。保存來源、選題規則、排除原因、題庫內連續序號、題號、revision、來源與驗證檔校驗值。每題列平台、CPU、記憶體、磁碟、網路、任務根目錄、交付位置、時限、同時容器峰值及評分規則。未知需求列入阻擋原因。HumanEval 只發送原 prompt 和統一交付指示，測試與參考解分開保存。

`plan.py` 先依完整題單展開 `PairSpec`，每對含兩個 `TrialSpec`，再篩選。固定先 Terminal-Bench 再 HumanEval，各自重設序號。每題以 `(ordinal - 1) % 3` 左移 Claude、Codex、agy，奇數先 Native，偶數先 Dry。先列三家第一模式再列三家第二模式。篩選不重新編號。首次 run 保存全題單快照，未選項保持未執行。初次選一對，後續以同一批次 resume 擴大範圍，已完成兩筆時完整預覽最多新增 88 筆。

## 識別與恢復

`store.py` 使用 `results/<campaign>/plan.json`、`pairs/<pair_id>/pair.json`、`pairs/<pair_id>/<mode>/<attempt>.json` 和 `report.md`，後三者均在批次內。目錄私有。暫存檔寫完同步後同目錄原子替換。每批次同時只允許一個寫入程序，報告只讀完整快照。磁碟錯誤立即停派，先回收已啟動資源。

- `plan.json` 固定 schema、批次、執行種類、題單校驗值、順序、排程及各家非敏感設定。`pair_id` 取批次、題庫版本、題號、harness 的穩定識別。未準備映像也能顯示待執行或受阻的配對。
- `pair.json` 於首次派送前鎖定 `fingerprint`。對排序鍵、緊湊 UTF-8 JSON 取 SHA-256。涵蓋題目與驗證版本、映像 digest、平台、實際工具與模型設定、effort、權限、網路、時限、資源、兩組 profile 配置版本、訂閱來源邏輯別名、Drydock 與評測 revision、排程和並行上限。排除秘密、秘密雜湊、篩選器、時間和容器 ID。設定漂移要求另開批次，實測不符則保留證據並排除比較。
- 每筆主鍵為 `campaign + pair_id + mode + attempt`。首次正式嘗試為 1，追加取下一號。主表只比較同批次、同指紋、同對的兩筆 #1。禁止以 #2 補 #1、跨模式選最佳值或混合替身與正式結果。
- 未啟動項維持 `pending / blocked / deferred` 和原因，可重新預檢。取得額度後先持久化 `reserved`，送出前寫 `dispatching`，收到啟動確認後寫 `running`。結束先存結果，再標 `cleaned`。清理狀態與成績分欄。崩潰時先查租約、容器標籤和完整結果，只有能證明未送出的保留可還原 pending，保留事件另存，未送出不消耗首次嘗試序號。送出與確認間中斷記 `unknown`，禁止自動重送。

## 容器與執行契約

1. `images.prepare(task, harness) → PreparedTask`。按[映像規則](SYSTEM_DESIGN.md#hybrid-image-與容器生命週期)在無登入階段建置，保存來源、快取鍵、最終 digest、平台、峰值和題目副本。只允許映像引用差異。任務根目錄、官方判分或服務無法保留時阻擋。兩模式各自核對實際 digest 和不同容器 ID。
2. `terminal.execute(spec, prepared, lease, backend) → TrialResult`。每次建立單題 Harbor job，樣本 1、內部並行 1、重試 0。只使用準備好的本地副本。`agent.py` 提供 NativeAgent 與 DryModeAgent。兩者使用相同輸入與路徑，Native 直接呼叫原生 CLI，Dry 經 JSON stdin 呼叫既有 dry-worker。共用計時器。安裝階段僅檢查工具，不在 trial 更新版本。回收認證後才交原題 verifier，保存原始分數與通過規則。
3. `humaneval.execute` 同簽名。每次在新目錄要求一份 UTF-8 `completion.py`，只含接續 prompt 的文字。拒絕缺檔、非一般檔、連結和越界路徑。不擷取 Markdown、不重排縮排、不補答案。結束 agent 並卸除憑證後，將原 prompt、原樣 completion、原題 test 及 entry point 的 check 呼叫交給無網路、受資源限制的新容器。測試不在 Host 執行。
4. `backend` 提供 `probe`、`native_argv`、`dry_options`、`parse_usage`。只傳非敏感設定與受控執行引用。核對 model、effort、版本、工具授權與實際工作路徑。`--worktree` 僅授權。逾時採共同單調時鐘截止點，保留原題限制，無法對齊內部時限時阻擋。逾時或取消回收整個程序群組，驗證器逾時與模型任務逾時分開。
5. `scheduler` 收到結果立即保存，在 finally 回收程序、容器、暫存、租約，最後重建該題報告。無法證明清理完成時停止派工。Harbor 原始 job、trajectory、stdout、stderr 只允許在已驗證的短期隔離區處理，不搬入結果目錄。

## 訂閱放行條件

`doctor.py` 與 run 共用預檢。`backends/<harness>.py` 按[各家策略](SYSTEM_DESIGN.md#各家策略)提供實作。檢查結果按 harness、模式、映像、CLI 版本、隔離策略與來源別名記錄。每次啟動重新確認，舊版結果不可沿用。

- 可信 CLI 才可讀取專用來源。任務命令、檔案工具、子程序和 verifier 均不得取得認證。先以唯一假值在相同執行路徑測試檔案、環境、輸出、網路與清理。若無法強制隔離任意工具操作，回傳 `blocked:credential_isolation`。單純唯讀掛載、不同 cwd 或掃描未發現假值均不足以放行。
- 專用來源唯讀。若需更新，只能在經驗證的私有 tmpfs 操作，禁止同步回 Host。在無題目的可信環境依序驗證兩模式登入、更新與新容器再次登入。無法辨識訂閱、來源失效、可能回退 API 或缺乏隔離證據時不送模型。不得將 token 放入 argv、Docker 設定、映像或正式紀錄。
- 若隔離需要新增容器，納入峰值。原題工具語意或權限受影響時停止。現有 PoC 未證明任何一家能滿足此條件。只有針對該家驗證通過後才能啟用 live。

## 雙槽與持久化

`capacity.py` 以同一主機帳號下的 `~/.drydock-eval/state/` 管理所有批次。以 OS 檔案鎖保護租約清單的讀取、檢查及原子更新，長時間工作在鎖外執行。租約含 owner、trial ID、資源、來源別名、容器標籤與階段。禁止僅憑 PID 消失或過期就釋放。啟動時先盤點未完成租約與帶本專案標籤的容器，只回收能確認歸屬且已失去 owner 的資源。未知歸屬保留額度並報錯。

`scheduler.drive(plan, execute, clock, capacity)` 在同批次只開一題。每次事件後重掃優先清單。

1. 跳過已啟動、來源冷卻中、前一模式尚未回收或未知的項目。已判定的任務失敗不擋第二模式。已限流的第一模式在來源重新可用且清理完成後可接續第二模式。
2. 原子保留 trial 槽、生命週期容器峰值、CPU、記憶體、磁碟、harness 與標準化來源 ID。全機最多兩個 trial、兩個評測容器，每家和每來源各一。單槽執行要求全程不與其他批次重疊。建置、登入檢查和恢復也須納入額度，建置與正式計時互斥。
3. 暫時放不下則找下一筆，單獨也放不下則 blocked。直到滿載或無候選才等待完成或資源事件。限流記錄來源與可恢復時間，無時間則待明確續跑及重新檢查。當題只剩冷卻項目時記 deferred、輸出部分報告，再跑下一題。全部來源冷卻時保存退出。
4. 以 Host 時間線記錄排隊、實際順序、重疊 trial ID、每題牆鐘及原因。兩試次重疊負載不同時標示。中斷停止派工並收尾。續跑從原題單最早可用項目開始。

## 量測與離線報告

`measure.py` 計時從容器內即將啟動 CLI 至程序結束且輸出讀完，保存 `elapsed_ns`。`report.py` 僅讀白名單欄位。每筆除識別及清理資訊外至少包含以下資料。

| 欄位 | 寫入與判讀 |
| --- | --- |
| `order, started_at, ended_at, queue_ns, overlaps` | UTC 起訖供稽核。環境建置、登入、驗證另計，不能以 Host 時差推算 CLI 耗時。 |
| `image_digest, container_id, model, effort, versions, configured, observed` | 保存實值或未知原因，對照 pair 設定。只保存配置摘要，不保存實際 prompt。 |
| `outcome, stage, reason_code, exit_code, reward, verified` | `passed / failed_verification / failed_execution / timeout` 進品質分母。`infra_error / rate_limited / unknown / cancelled` 及未啟動項分列。驗證器故障屬 infra_error。CLI 完成不等於 passed。 |
| `usage.input, cached, output, scope, precision, source, missing_reason` | 按[各家用量口徑](SYSTEM_DESIGN.md#計算口徑)正規化，來源分 round 或全新單輪 session。負值、快取超界或未知欄位只排除受影響指標及其衍生值。缺值用 null。 |

按批次、並行設定、harness、題庫分組。雙側都可判定才列雙通過、單通過或雙失敗，其餘列不完整。每項效能指標只取雙通過、同條件且該項皆有效的配對。未快取為 input 減 cached，總量為 input 加 output。列樣本數、兩側中位數、逐題百分比中位數及其獨立分母。各題 `100 × (N − D) / N`，N 為 0 僅略過比例。先計算再顯示時取兩位小數。報告按固定題序、harness、模式與序號輸出，避免使用當下時間，重算須逐位元相同。

固定案例中，三題時間為 (10, 8)、(20, 30)、(0, 1) 秒。兩組中位數為 10 和 8 秒，有效節省率為 20% 和 −50%，中位數 −15%。若再加一題只有 Native 通過，時間樣本數仍為 3，品質分母各為 4（假設 Dry 驗收失敗）。若另一題限流，另列且不增加該模式分母。
