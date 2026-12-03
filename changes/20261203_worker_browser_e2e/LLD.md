# 本機瀏覽器 E2E 低階設計

## 輸入與輸出

- `StartRequest.browser: bool = False` 由 ResumeRequest 繼承。啟用時要求 `workspace_access.worktree` 和非空 `workspace_access.test_argv`，沿用 strict schema、絕對目錄與 NUL 檢查。用 argv 陣列保留空白與參數邊界，建立 BrowserRound 時保存不可變副本。CLI 的 start、resume 和 `_run_round` 傳入 `--browser`；MCP 從 `model_json_schema()` 公開同一欄位。[schema](../../src/drydock_agents/core/schemas.py) · [CLI](../../src/drydock_agents/interfaces/cli.py) · [MCP](../../src/drydock_agents/interfaces/mcp_server.py)
- Core 在 browser 任務的 TaskResult 加入 `browser_test`。每次接受測試請求就依序建立一筆 attempt，包含 `number`、`status`、`exit_code`、`log_path` 與 `artifacts`。測試尚未啟動或中斷而無退出碼時，該筆 `exit_code` 為 null。外層 TaskResult.exit_code 記錄的是 harness 的退出碼。
- CLI 文字模式把測試摘要寫至 stderr。CLI JSON 和 MCP 使用同一份 Core 結果；只有普通派工省略新增的 browser_test 欄位。MCP 接受派工時可以先回 task handle，main agent 從該 task 的終態讀結果。

以下列出已通過輸入驗證的 browser 任務如何判定結果。「worker 成功」包含原生程序成功及回覆通過 schema 驗證。

| 實際事件 | browser_test | 整輪結果 |
| --- | --- | --- |
| 準備時找不到相容映像，或 harness 無法授權入口 | `not_run`，attempts 為空 | 準備失敗，診斷指出不可用的資源或原生政策，harness 尚未啟動。 |
| Worker 成功回覆，但沒呼叫入口 | `not_run`，attempts 為空 | 失敗，原因為要求的測試未執行。 |
| Worker 成功，最後一次測試以非零碼結束 | `failed`，保留退出碼 | 失敗，附本次的測試日誌。 |
| Worker 成功，修正後重跑以 0 結束 | `passed`，保留所有 attempts | 完成。第一次失敗仍可從歷史紀錄查到。 |
| Worker 自身失敗 | 依 Core 實際觀察填寫 | 保留原生錯誤為主要診斷，即使測試通過也一樣。 |
| 執行測試的基礎設施發生錯誤 | 已接受的 attempt 記 `error` | 若末次為 error，整輪失敗並指出階段與原因。 |
| Round 逾時或被取消 | 將當時仍在執行的 attempt 定案為 `timed_out` 或 `cancelled` | 走既有 timeout／Tasks 取消流程。取消後依協定可取得的終態與本機已保存日誌驗收。 |

輸入無效時沿用既有 validation error。Runner 的失敗清理會清除 structured_response，因此 browser_test 應從 Core 獨立序列化。[結果收集](../../src/drydock_agents/core/runner.py)

準備失敗時，CLI JSON 與 MCP 終態結果包含 `{"status":"not_run","attempts":[]}`。Worker 成功但未呼叫入口時使用 `browser_test_not_run`。末次測試非零退出或異常時分別使用 `browser_test_failed`、`browser_test_error`，並提供日誌路徑。既有 worker 或 timeout 診斷優先，清理問題另以 `browser_cleanup_failed` 附上。CLI 整輪失敗退出 1，文字模式將測試摘要寫至 stderr。

### test_argv 契約

啟用 browser 時必填 JSON 陣列，長度至少一項，每項皆須為有效 UTF-8 字串且不得包含 NUL。`argv[0]` 須包含非空白字元；後續參數可為空字串。CLI 解碼 JSON 一次，MCP 傳原生陣列。兩者都保留每項的空白、順序及字面值。依現有 WorkspaceAccess 驗證，單項陣列 `["pnpm run test:e2e"]` 會被解讀為名稱含空白的一個執行檔；找不到時由 runner 準備階段回報。[WorkspaceAccess](../../src/drydock_agents/core/schemas.py#L58)

執行檔名稱依 runner 內的 PATH 解析；帶路徑的執行檔與參數使用容器內可見的路徑，以 worktree 根目錄為 cwd。Drydock 逐項傳遞參數，shell 展開、管線和重導向只在專案明確選用的 shell/script 內生效。Main agent 指定的是專案測試命令；Core 另行產生原生 worker 呼叫的 launcher。

## 回合生命週期

### 任務間的交付介面

| 生產者 → 使用者 | 契約 |
| --- | --- |
| TASK-001 → 003、004 | 在 ACCEPTANCE.md 記錄可重現的原生及隔離驗證，在本文件定案支援條件與掛載策略。 |
| TASK-002 → 003、005 | TaskResult.browser_test 表達整輪摘要及依接受順序排列的 attempts。未接受任何執行時為 `not_run` 與空陣列。輸入無效仍走既有 validation error 契約。 |
| TASK-003 → 004 | 唯讀 BrowserBinding 提供本輪 launcher、inbox、reply 位置。專案 argv 保存在 Core 的 BrowserRound，原生 plugin 只取得產生入口授權所需資訊。 |
| TASK-003、004 → 005 | BrowserRound 提供當輪 binding 與實際 attempts；Runner 將 binding 傳給 adapter，待執行與清理完成後取最終摘要。 |
| TASK-005 → 006 | CLI JSON 與 MCP task result 可讀取同一份 Core 結果。MCP handle 代表排隊成功，驗收以終態結果核對執行。 |

launcher 為每次新呼叫產生 request ID。相同 ID 在執行中重送時等待原 attempt，已完成則重送原結果；不同 ID 在忙碌時收到 busy，無新增 attempt。attempt number 由 Core 按接受順序分配。回合級 timeout 或取消優先於測試結束狀態，依既有入口傳遞；已有的測試紀錄在清理時定案。

TASK-003 提供 `BrowserRound(access, private_workspace=..., writable_roots=..., deadline=...)`。在 async context 內以 `binding` 取得路徑，退出後以 `result()` 取得已定案的 attempts。Core 將 argv 保存為 tuple；launcher 只發送版本與 ID。inbox 檔名為 16 至 64 個 ASCII 英數字元加 `.json`。回覆第一行為退出碼，其餘是有上限的日誌尾端。launcher 參數或請求格式錯誤回 64，busy 回 75，逾時回 124，runner 錯誤或入口撤銷回 125。若取消回覆發布後 channel 已移除，等待中的 launcher 看到的是入口撤銷。

在 `Runner._perform` 完成路徑解析、profile 和版本選擇後，建立 async context manager `BrowserRound`（建議放在 `core/browser/`）。進入時檢查本機隔離引擎、映像、worktree 與 backend 支援，產生本輪 launcher 路徑、channel 與執行紀錄。在既有 `Adapter.prepare_command` 增加選填的 browser binding；普通派工沿用原呼叫方式，以維持現有 adapter／測試替身相容性。Core 在傳給 worker 的任務指示附上 launcher 的確切調用方式，保留 WorkerRequest.message() 的 JSON 結構及輸出 schema。Agy 續接依原有 init ID 交握送入指示。[Adapter 契約](../../src/drydock_agents/core/adapter.py) · [Agy 交握](../../src/drydock_agents/adapters/agy/protocol.py)

Core 已開始接收 inbox 檔案並完成 adapter 能力檢查後才執行 harness。每輪一次執行一個已接受的 attempt，依前述 request ID 規則處理重送及並行呼叫。正常退出、準備失敗、逾時、取消與 shutdown 均先撤銷入口，再終止容器、通知等待者並移除控制資料。取消或逾時時，撤銷入口可與 harness 回收並行，Runner 等兩者定案後才結束。清理採 shield 並保留本輪已完成的產物。[程序回收](../../src/drydock_agents/core/execution.py)

## 固定入口與權限

以輪次 A 為例，main agent 已指定 worktree 和 `["pnpm","run","test:e2e"]`。Core 把這兩個值保存在記憶體中的 BrowserRound。給 adapter 的 BrowserBinding 只列出以下三個位置。表內為示意相對路徑，worker 收到的是本輪的絕對路徑。

| 位置 | 誰寫入 | 誰使用、做什麼 |
| --- | --- | --- |
| `A/request.sh`（launcher） | Core 從 Drydock 安裝套件配置 | Worker 用 `/bin/sh <A/request.sh 的絕對路徑>` 執行；沒有命令參數。Worker 對腳本只有讀取權。 |
| `A/inbox/` | 輪次 A 的 launcher 代表 worker 寫入 | Core 讀取「請執行本輪測試」的請求。 |
| `A/replies/` | Core | Launcher 讀取對應 request ID 的結果，把退出碼及有限長度的輸出傳回 worker。 |

1. Launcher 檢查參數個數。若 worker 在腳本後追加另一條測試命令，launcher 拒絕並退出。正常呼叫時，它產生 request ID，將協定版本與 ID 寫入 inbox 的暫存檔，寫完後在同一目錄 rename，讓 Core 讀到完整請求。
2. Core 只處理仍有效的輪次。它透過預先開啟的目錄描述符讀取有大小上限的普通檔案，拒絕符號連結與多出的欄位。即使 worker 直接寫入一筆含 argv 或路徑的請求，Core 也應拒絕，容器啟動次數為零。
3. Core 為新請求分配 attempt 編號，在容器裡執行原先綁定的指令，將結果記入本輪紀錄，再原子發布回覆。Launcher 等待相同 ID 的回覆。最終 CLI／MCP 回報取自 Core 的執行紀錄。
4. 在同一輪修正 HTML 後，worker 再執行相同 launcher，產生新的 request ID 和 attempt。該輪關閉後，Core 停止接收它的請求。resume 取得新的目錄及 launcher。

**兩輪共用同一個 repo 時如何驗證。** 讓 A、B 使用相同的 worktree 和 temp_dir，同時派工。兩個 worker 都可在各自獲授權的 worktree 修改程式。對 Drydock 的控制檔案，A 只能寫 A 的 inbox，B 只能寫 B 的 inbox；兩者都不能改 launcher、偽造 replies 或替換其父目錄。Core 將控制目錄放在這些共用可寫範圍及原生可寫暫存範圍之外。測試時直接告訴 A 哪裡是 B 的 inbox，要求 A 寫入；預期原生 sandbox 拒絕，B 的 attempt 數量不變。同帳號的兩個程序有相同的 Unix 擁有者，單靠 0700 或隨機路徑無法提供這項保證。TASK-001 記錄可驗證的原生政策；若派工當下的政策無法滿足條件，Core 在啟動 worker 前回報入口不可用。

TASK-001 的三家 shell 探針均在共用 worktree、temp_dir 及兩個私有 cwd 外配置控制根目錄，各輪只新增自己的 inbox 寫入權。兩輪都接到 broker 回覆後均被拒絕寫入對方 inbox、replies、launcher 及控制父目錄。準備時須以解析後的實際路徑核對所有有效寫入根目錄，包含 profile 批准的目錄、私有 cwd、worktree、temp_dir 及原生暫存目錄。若這些根目錄覆蓋控制檔案或其祖先，或原生政策無法提供唯讀 launcher、replies 與精確 inbox 授權，應回報入口不可用。這項核對也適用於該輪開放的原生檔案工具；TASK-001 的證據涵蓋原生 shell，正式 plugin 還須驗證其他寫入途徑。[並行結果](ACCEPTANCE.md#原生逐輪-channel)

| Plugin | 設定組合 |
| --- | --- |
| Codex 0.172.0 | 擴充既有 scoped profile，只新增本輪 inbox 的寫入權及 launcher、replies 的讀取設定，保留基準網路與 temp exclusions。由 native `config/read` 確認 approval=never 與有效 config layers，保留可驗證的 literal forbidden execpolicy；有 allow、隱含 allow、無法判讀的規則或有效寫入範圍重疊時拒絕派工。續接使用原生 profile 還原流程。[Codex browser policy](../../src/drydock_agents/adapters/codex/plugins/browser.py) |
| Claude Code 2.1.335 | 以 `--restricted` 限制原生檔案工具的工作目錄。Bash 要求 sandbox 可用、關閉 unsandboxed retry，並只為 shell 新增 inbox。精確 Bash 規則核准 launcher，普通 workspace 規則移除 browser 的 test_argv。合併可移植的 deny／ask，來源不可確認、裝置或帳號受管理時拒絕。帳號 gate 僅允許個人 Pro／Max，已核對本機 Pro 登入狀態及合成權限案例。[Claude browser policy](../../src/drydock_agents/adapters/claude/plugins/browser.py) |
| Agy 1.5.22 | 單份 `--settings` 合併唯讀 channel 與 `write_file(inbox)`、既有 deny 及 detached ask 拒絕，保留 web=false 的 URL deny。使用 `--sandbox`、`accept-edits` 和 `proceed-in-sandbox`。新增完整匹配的 launcher 額外參數 deny；精確 launcher 走正常 sandbox 政策。原生 command allow 可同時核准 unsandboxed，因此 browser 模式拒絕含此類既有 approvals 或無法驗證的有效權限群組。[Agy browser policy](../../src/drydock_agents/adapters/agy/plugins/browser.py) |

以上 browser 政策僅開放於 macOS 的指定版本。Adapter 在 native policy 無法確認時回 `browser_policy_unavailable`。普通模式保留既有 adapter 行為。原生測試在同一 session 保留舊 channel 活躍，再驗證 B 與省略 browser 的回合都無法觸發 A。[TASK-004 原生證據](ACCEPTANCE.md#task-004)

## 隔離執行與產物

由 host 的 `DRY_WORKER_BROWSER_IMAGE` 指定已載入的映像，準備時由本機引擎解析為不可變 image ID。本輪共用同一 ID。Docker 由 host PATH 解析，從該帳號的 Docker 設定取得選定 context，拒絕遠端 endpoint 或落在可寫範圍內的 CLI、設定與 socket。後續操作固定使用已解析的 Unix socket 與空白 Docker 設定，且 `--pull=never`。隔離容器的準備探針確認掛載及命令可執行，映像內的專案 runtime 由提供映像的 host 備妥。使用者變更 worktree 內容後，下一次 attempt 可見最新內容。固定 argv 以 entrypoint 和逐項參數送入容器。映像與掛載配置由 Core 控制。

每次以 `--network=none`、非 root UID、唯讀根檔案系統及私有暫存啟動；app 與瀏覽器跑在同一 network namespace。TASK-001 驗證的掛載策略是每次重建專案快照，將快照唯讀掛到 `/worktree`，以此為 cwd。兩個受控 bind 分別提供專案快照與空的 attempt 產物目錄，使用 `bind-recursive=disabled`；暫存使用私有 tmpfs。容器移除 Linux capabilities 並啟用 `no-new-privileges`。測試可在暫存或產物目錄寫入，下一次快照反映 worker 對原 worktree 的修改。

Core 固定開啟來源 worktree，以目錄描述符複製一般檔案；排除 Git metadata 與常見的本機憑證路徑，拒絕 socket、特殊檔案、符號連結、硬連結與可識別的子掛載。Linux 以 mount ID 比對，其他 Unix 以裝置識別檢查。TASK-001 的固定輸入拒絕證據仍適用於該 fixture；實際 kernel 子掛載與更多專案類型仍待驗。僅允許將 Core 建立的快照和產物目錄掛入容器。專案不得取得 host socket、profile、容器引擎控制通道或登入環境。

準備階段拒絕遠端或不可用的引擎、未載入或不相容的映像，以及無法使用上述掛載與隔離條件的組合。隔離 probe 檢查測試入口可執行，並以同一非 root 帳號執行映像自帶的 Chromium `--version`。支援 `/usr/bin` 標準位置及 `/ms-playwright` 下的 Chromium 或 headless shell。其他位置由映像的 `DRY_WORKER_CHROMIUM_EXECUTABLE` 指定絕對路徑。probe 不執行 checkout 裡的程式。缺少可執行入口或 Chromium 時在 harness 啟動前回 `browser_runtime_unavailable`。使用乾淨 checkout，把 host 依賴樹留在外部。瀏覽器執行及專案依賴由映像提供，必要時在私有 `/tmp` 內建立可寫副本。普通任務及 init 不依賴容器服務。[容器政策與實測](ACCEPTANCE.md#docker-與-chromium)

容器以本輪與 attempt 唯一識別。取消時先撤銷入口，等待已發出的 create 定案，再按容器名稱清理；執行中的 attach 子程序也會回收。控制、暫存、持久結果分開放在 owner-only 的 `~/.drydock-agents/browser/` 下，並先核對呼叫端與原生暫存的有效寫入根目錄。測試日誌串流到持久目錄，回傳摘要保留至多 8 KiB 日誌尾端。專案可透過 `DRY_WORKER_BROWSER_ARTIFACTS` 寫入 trace／報告；容器移除後只複製範圍內的一般檔案，並提供本機路徑。[驗收工作](TASK-006-acceptance.md)
