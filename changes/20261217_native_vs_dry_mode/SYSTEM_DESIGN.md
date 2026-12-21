# Native vs Dry Mode 評測系統設計

[需求與驗收條件](README.md) · [目前證據與驗證順序](VALIDATION.md) · [子專案操作說明](../../evaluation/README.md)

核心決策是由評測端在相同條件下啟動兩種 Agent。**Harbor 在題目環境內呼叫 Drydock**。Drydock 不需要知道 Harbor、題庫或報告的存在。除了下方明列的離線 PoC，其餘為預定設計。

## 執行架構

```mermaid
flowchart TD
    P["固定題單、模式、版本與資源"] --> R["evaluation 依題序與模式產生工作清單"]
    R --> C{"環境及認證檢查通過？"}
    C -->|"否"| B["記錄受阻原因，不啟動模型"]
    C -->|"是"| H["取得資源後建立獨立容器"]
    H --> N["Native adapter → 原生 CLI"]
    H --> D["DryModeAgent → dry-worker start → 原生 CLI"]
    N --> M["保存時間、用量與執行狀態"]
    D --> M
    M --> V["隔離憑證後以原題驗證器評分"]
    V --> T["保存逐次結果並清除容器資源"]
    B --> J["JSON 紀錄"]
    T --> J
    J --> S["離線配對與 Markdown 報告"]
```

同一題同一家 harness 的兩條路徑依序各跑一次，不同 harness 可並行，容器、對話與可寫目錄互不共用。任何階段發生例外或中斷都須進入收尾。無模型的檢查不計入正式題目。

| 邊界 | 責任 |
| --- | --- |
| Repo 根目錄 | 提供指定 revision 的 Drydock。保留 CLI、MCP、profile 隔離與 adapter 的既有權限規則。 |
| [evaluation/](../../evaluation/) | 獨立管理 uv 依賴、題單、兩種啟動器、認證策略、計時、驗收及報表。既有 [pyproject.toml](../../evaluation/pyproject.toml) 固定 Harbor 0.29.0。 |
| Host 的 `~/.drydock-eval/` | 僅供評測的認證來源及非敏感設定。依 backend 分開管理，目錄僅帳號本人可存取。不得整個掛入容器。 |
| Agent 執行環境 | 同一配對共用已固定的映像，每次建立新容器。只取得當次題目與必要權限。 |
| Verifier | 在無模型憑證的環境讀取原題規定的成果並驗收。若原題要求同一容器，需先確認原生程序已回收且認證已不可讀。 |
| 本地結果目錄 | 逐次 JSON、彙總 Markdown。預設使用 `evaluation/results/`，排除於 Git，禁止收集 profile、原始環境或含憑證的日誌。 |

## 題單與對照條件

題單是可追蹤的實驗輸入。HumanEval 記錄來源 commit、problem ID 和資料校驗值。Terminal-Bench 2.1 記錄 [Harbor Hub 版本](https://hub.harborframework.com/orgs/terminal-bench/datasets/terminal-bench-2-1/5/readme) `terminal-bench/terminal-bench-2-1@5`、各題 ID、revision、原始映像與驗證設定。把可用的 CPU、記憶體、架構、外網需求、時限、任務目錄及產物位置列入檢查。先固定候選與排除理由，再執行模型。

每個配對的識別資料包含題庫與版本、題號、harness 與版本、實際模型、推理強度、資源、權限、兩組 profile 設定版本、Drydock revision 及評測程式版本。將這些非敏感資料正規化後產生設定指紋。不得把憑證或其雜湊納入指紋。模式和嘗試序號另列。每個 harness 在各題庫內按題序交替先跑的模式，保存實際執行順序。

兩組都從同一份原題初始狀態建立隔離副本。Native 保留原生預設載入及固定的評測配置，Dry 經正常派工。報告區分「已配置」與「確認有載入」，不可將無法觀察的部分記為零。若官方題目要求特定工具或提供必需的 skill，事先檢查兩邊的可用性。Drydock 正常過濾導致的任務失敗保留為失敗。若是測試環境缺套件或錯誤授權，另列環境失敗。

## Hybrid Image 與容器生命週期

Terminal-Bench 2.1 沿用每題的官方環境。建置器讀取原題 `task.toml`，優先解析預建映像的不可變 digest。只有建置規格時才依原題目錄建置並保存 digest。從該基底加入隔離的 Python runtime、指定 harness、Drydock 和共用計時器。保留原題的系統 Python、工作目錄、使用者、必要服務與測試。HumanEval 可跨題共用固定的 Python 執行環境，測試程式另在無憑證的隔離環境執行。

| 階段 | 操作與不變條件 |
| --- | --- |
| 建置 | 在計時與認證之前建置。快取鍵包含基底 digest、平台、建置規格、runtime 與工具版本、安裝腳本和 Drydock wheel 的校驗值。把變動較頻繁的 Drydock 放在後層。不得把 Host profile、整個 repo 或密鑰傳入 build context。 |
| 使用 | 同題同 harness 的兩個模式必須指定**相同的最終映像 digest**。Native 直接執行原生 CLI，已安裝的 Drydock 不參與該次派工。每個 trial 都從乾淨映像建立新的容器，禁止讓上一輪的檔案或對話進入下一輪。 |
| Harbor 接線 | 由 evaluation 準備執行用的題目副本，僅覆寫評測環境的映像引用，保留原始來源、差異紀錄、指令、資源、驗收及評分設定。核對實際啟動的映像。若無法保留原題語意，整對標為受阻。 |
| 回收 | 容器與暫存資料每輪清除。映像只在沒有活躍使用者後才可回收，可保留給後續重跑。只管理 evaluation 自己的衍生映像，不全域清理 Docker 快取。 |

每題三家可各有一個衍生映像，兩個模式共用。10 題 Terminal-Bench、三家 harness、各一個版本，在沒有快取命中的一般單服務情況下，計畫是 30 個建置組合、60 次 trial。容器上限與磁碟快取數量分開管理。預設逐題準備映像，計時期間不安排下一題的建置。

## 以題目與模式排程

**Task 是排程邊界，Trial 是執行單位，Pair 是統計單位。** 同一題三家各有 Native 與 Dry 兩個 trial。全部執行時，題目有六筆工作、三個配對。當前題目所有工作完成、延後或明確受阻後就產生該題報告，再前往下一題。

下列為 evaluation 排程設定的設計範例，尚未實作。這些鍵不直接傳給 Harbor。

```toml
[scheduler]
strategy = "task_first"
max_concurrent_trials = 2
max_concurrent_containers = 2
max_concurrent_per_harness = 1
max_concurrent_per_credential = 1
mode_order = "alternating"
harness_order = "round_robin"
samples = 1
max_retries = 0
```

### 產生有序清單

1. 每個題庫使用已固定的題單位置，從 1 起算。奇數題優先 Native，偶數題優先 Dry。同一題的三家都採用同一先後關係。
2. 初始順序為 Claude、Codex、agy。每往下一題循環左移一位。先按此順序排入優先模式，再按相同順序排入另一模式。最後才套用單題、單家及已完成項目篩選，避免續跑改變原順序。
3. 第一個模式是同一家第二個模式的前置條件。其他家的第二個模式可與尚未完成的第一個模式重疊。驗收失敗仍可執行另一模式，以保留品質比較。若前一輪狀態未明、認證失效或環境不再可比，先暫停該配對。

假設每個 trial 只占一個容器，資源皆足夠，且兩槽同時完成，排程如下。表格每列只示意當下可派的工作，沒有固定輪次或等待屏障。

| 題目 | Slot 1 | Slot 2 |
| --- | --- | --- |
| T01 | Claude Native | Codex Native |
| T01 | agy Native | Claude Dry |
| T01 | Codex Dry | agy Dry |
| T02 | Codex Dry | agy Dry |
| T02 | Claude Dry | Codex Native |
| T02 | agy Native | Claude Native |

### 有空位就補工作

每次啟動、完成、清理結束或限流狀態更新時，從原清單找第一個符合條件的 trial。一次原子保留所需的容器、CPU、記憶體、磁碟、harness 和認證來源，再建立執行紀錄與啟動工作。重複選取直到滿載或找不到可執行項目。若第一筆被擋住，繼續看後面的項目。沒有符合條件的工作時允許空槽。

例如 T01 的 Codex Native 先完成，空位立即交給 agy Native。若 Claude Native 仍在執行而 agy Native 也完成了，Claude Dry 尚不可執行，改派 Codex Dry。整個過程不用等同一列的另一個 trial。若只剩同一家，兩個模式依序執行。

| 情況 | 排程器決定 |
| --- | --- |
| 資源不足 | 先扣除其他服務與預留資源，再按題目要求決定是否能放入。若一筆工作單獨可跑就等空位，單獨也不符合則標記受阻，不降低官方限制。 |
| 多容器題目 | 一個 trial 可能同時需要 agent、服務容器或獨立 verifier。按生命週期的最大同時用量預留，不把兩個 trial 當成恆等於兩個容器。需要兩個容器的 trial 獨占本機額度，超過兩個或無法確認需求時先列為受阻。 |
| 同一認證或 harness | 不論模式都共用鎖。認證用非敏感的邏輯識別碼，別名映射到同一來源。不同 harness 若共用來源也互斥。鎖涵蓋準備登入、執行及清理，跨本機評測程序生效。 |
| Rate limit | 已發送的 trial 保存限流結果，不自動重送。暫停該認證來源，繼續當前題目其他可執行項目。記錄可用的恢復時間。當前題無其他工作可跑時將剩餘受影響項標為延後並彙整，繼續下一題可用的來源。 |
| 中斷或清理失敗 | 停止派新工作，等待回收並保存已完成結果。未能確認已回收的容器仍占配額。恢復時先盤點現存資源，再釋放保留或標為待人工確認。 |

若所有來源都被限流，保存進度並停止，避免忙等。恢復時優先處理原題單中已解除限制且尚未啟動的項目，重新彙整受影響的題目。已啟動的失敗或未知嘗試依[重跑規則](#結果保存與重跑)處理。

### 與 Harbor 的分工

兩個題庫共用 evaluation 排程器。Terminal-Bench 每次只交付一個已選定的題目與 Agent 組合給 Harbor，單一呼叫固定一個樣本、零次自動重試、內部並行上限 1。以執行識別隔離 job 目錄。不要同時在外層和 Harbor 各開兩個槽。HumanEval 也須先取得相同的主機與認證額度。

[Harbor Job Configs](https://docs.harborframework.com/jobs/configs) 的 agent 並行限制只涵蓋該 job 的 Agent 執行階段。跨 job、跨題庫、認證更新與額外服務的資源管理由 evaluation 統一負責。若未來改用單一 Harbor job，仍須滿足同樣的限制。

### 時間比較與報告

本機預設最多兩個 trial、兩個評測容器。需要減少資源競爭時將 `max_concurrent_trials` 設為 1，仍保留同一題序和模式順序。並行上限是容量限制，不是預期加速倍率。

在設定指紋中加入排程策略、並行上限、資源與映像 digest。每筆記錄預定順序、實際起訖、等待時間、同時執行的其他 trial、限流或延後原因。等待、建置與清理不算入模型任務耗時。每題另列整體牆鐘時間，供檢視吞吐量。循序與並行結果分開彙總，不跨設定配對。即使設定相同，兩邊實際並行負載不一致時也要標記，不能將所有時間差解讀為 Dry Mode 的效果。

## Harbor 如何啟動兩種模式

依 [Custom agents](https://docs.harborframework.com/agents/custom-agents) 的 installed agent 介面，由 Host 的 Harbor 載入 `drydock_eval.agent:DryModeAgent`。Host 端安裝 Harbor 不會將 dry-worker 或原生 harness 安裝進題目容器。

1. **準備映像**。以各題原始環境為基礎，在無憑證階段準備兩組共用的相同版本原生 CLI、Python、Drydock 及計時器。記錄映像 digest 與額外安裝內容。不能在 build 階段登入。現有 [DryModeAgent.install](../../evaluation/src/drydock_eval/agent.py) 只檢查兩個執行檔，尚未自動建置環境。
2. **Native**。優先評估重用 Harbor 內建 Agent 的安裝與認證能力。核對實際 argv、模型、預設提示、工具授權及額外注入內容。若內建 Agent 會改變比較條件，改由評測專案直接呼叫該 harness 的非互動 CLI。不要為了共用程式碼而強制繼承三家內建 Agent。
3. **Dry**。在容器內以 agent 帳號啟動 `dry-worker start --backend <backend> --input-format json --json --worktree <task-dir>`。經 stdin 傳遞原題及必要路徑。Native 取得相同題目和路徑資訊。Harbor 模型識別字須對應原生 CLI 可接受的模型名稱，明確核對解析後的模型與 effort。
4. **工作目錄**。[Runner](../../src/drydock_agents/core/runner.py) 建立私有 workspace。`--worktree` 是額外授權，不能假設 worker 的 cwd 等於題目目錄，亦不能假設每一題都在 `/app`。先以無憑證環境驗證讀取、寫入和必要命令。交付成果須出現在原題要求的位置。禁止透露測試答案、調低驗收標準或繞過 sandbox。
5. **回傳與驗收**。由兩組相同的容器內計時器記錄耗時。將可取得的 token 數回填 Harbor AgentContext。保存命令狀態、耗時及 verifier 結果。派工回傳 completed 仍須經原題驗收。

HumanEval 共用兩種啟動策略，每題只取一份 completion，預先固定兩組一致的輸出擷取規則。不得自動修補模型答案。測試函式與參考解不交給模型，產生的程式只在隔離環境測試。[HumanEval 原始專案](https://github.com/openai/human-eval) 提供題目及評分參考。

[Harbor Cookbook](https://github.com/harbor-framework/harbor-cookbook) 的 simple-task 可驗證容器與 verifier 接線，skills 可用於確認載入差異，multi-reward 可參考報表組織。這些是整合測試素材，不納入正式 15 題，也不修改 Terminal-Bench 原始 reward。

## 認證與生命週期

**共用的是評測帳號與登入來源。** 每個 trial 單獨建立執行狀態。Host 的 `~/.drydock-eval/<backend>/` 只保存必要的評測專用登入資料或安全儲存引用。容器內 Native 用各家的原生 profile，Dry 用該容器 OS 帳號下的 `~/.drydock-agents/<backend>/`。這與 Host 上日常派工的同名目錄完全隔離。

[profiles.py](../../src/drydock_agents/core/profiles.py) 從 OS 帳號決定路徑，會檢查私有目錄的擁有者與權限，並清除部分環境變數。容器啟動時應確認實際 UID、帳號家目錄和私有目錄權限。單純覆寫 HOME 或把 Harbor 的原生認證參數傳給自訂 Agent，均不足以證明 Dry 使用了訂閱。

### 各家策略

| Harness | 已知限制 | 優先驗證方式 |
| --- | --- | --- |
| Claude Code | [Harbor 認證解析](https://docs.harborframework.com/agents/agent-auth-resolution) 列出 `CLAUDE_CODE_OAUTH_TOKEN`。內建 adapter 可選擇 OAuth，但 Drydock 過濾此外部變數。 | 先核對內建 OAuth 是否能在不持久化密鑰的前提下使用。Dry 另驗證隔離 Linux profile 的原生登入。不得移除產品的環境過濾。 |
| Codex | Harbor 0.29.0 內建 adapter 可指定 `CODEX_AUTH_JSON_PATH`，會上傳至容器的 `/tmp/codex-secrets/auth.json`。上傳檔案與唯讀掛載的生命週期不同。 | 優先唯讀掛載評測專用 `auth.json`。若需寫入則只在 tmpfs 建立私有副本。只有上傳路徑、更新位置與日誌符合隔離條件時才重用內建流程。核對登入類型為 ChatGPT 訂閱。 |
| agy | [原生登入可能依賴 OS keyring](https://antigravity.google/docs/cli/troubleshooting/)。不能假設 macOS 的 token 檔可以直接在 Linux 使用。 | 用無題目的專用 Linux 登入容器試驗，把最少必要狀態保存至外部專用儲存，立即移除登入容器。後續只讀掛載。若需要不可攜的金鑰圈或只能使用 API Key，標記受阻。 |

### 每輪的安全檢查

| 階段 | 必須符合的條件 |
| --- | --- |
| 建置與登入 | 建置內容、Dockerfile、映像層、命令列、持久化環境設定和 Git 均無 token。禁止對已登入容器執行 commit。登入環境與執行公開題目的環境分離。 |
| 注入前 | 只提供該家必需資料。檔案來源唯讀，拒絕整個家目錄、其他 harness 及日常 profile。檢查訂閱與工具使用條件。禁止自動選用 API Key、付費 gateway 或其他付款方式。 |
| 可寫狀態 | 需要 refresh 時，將認證副本與其暫存、替換路徑都放在單輪專用 [tmpfs](https://docs.docker.com/engine/storage/tmpfs/)。核對實際掛載及 swap 風險，不依目錄名稱猜測。每個認證來源同時只跑一輪。 |
| 執行及評分 | 唯讀來源仍可被讀取。若任務程式能以相同 UID 取得憑證，單靠掛載或檔案權限不足。必須先驗證程序或環境隔離、網路限制及 verifier 無法取得密鑰。未通過只准執行假憑證測試。 |
| 清理與更新 | 回收子程序、移除容器與臨時資源，再檢查殘留。處理成功、失敗、逾時、取消與異常退出後的恢復。禁止把容器變更自動寫回 Host。若 refresh 使舊登入失效，停用該來源並要求重新授權。 |

[Docker stop 後仍可保留可寫層](https://docs.docker.com/reference/cli/docker/container/run/#clean-up---rm)。[Docker commit](https://docs.docker.com/reference/cli/docker/container/commit/) 排除掛載內容，但無法保護已複製到普通檔案層的副本。驗收使用唯一假憑證檢查映像、一般可寫層、日誌、快取、報告與產物。不得靠正式題目來驗證真實憑證是否會外洩。

## 計算口徑

**時間**。同一單調時鐘起於被測 CLI 啟動前，止於該程序退出且完整輸出讀取完畢。Dry 包含 dry-worker 自己的啟動、版本與權限預檢、harness 執行和回覆驗證。另列環境建置、登入、資料準備及官方評分。Harbor agent_execution 與 Drydock metadata.elapsed_s 可作診斷，但不得在兩組混用不同的計時起點。

**Token**。Native 依下表轉成共用數值，Dry 讀取 `metadata.usage`。優先採用 round。只有全新、單輪 session 才能用 session 累計值，註明來源、精度與版本。缺值不補零，遇到負數或快取大於總輸入時標示異常。

| 來源 | 輸入口徑 |
| --- | --- |
| [Claude Code](../../src/drydock_agents/adapters/claude/usage.py) | input_tokens、cache_creation_input_tokens、cache_read_input_tokens 三者相加。快取讀取只計最後一項。 |
| [Codex](../../src/drydock_agents/adapters/codex/usage.py) | input_tokens 已含 cached_input_tokens。現有 adapter 採 session 用量。 |
| [agy](../../src/drydock_agents/adapters/agy/usage.py) | 暫依既有推定，input_tokens 加 cache_read_tokens。session 範圍與 thinking tokens 歸屬保留註記。 |

**成績**。每個 harness、題庫、模式分別列出通過、驗收失敗、執行失敗、逾時、環境失敗、受阻、未知和未執行數。通過率分母採已正常進入任務且具可判定結果的嘗試，包含模型或工具造成的失敗與任務逾時。基礎設施失敗、限流、未取得授權、結果未明和未執行分列，不算通過。兩組並列分母及雙方通過、只通過一方、雙方失敗的題數。分母為零顯示 N/A。

**配對**。對每項指標分開選取雙方通過且該值有效的配對。以相同配對集合計算兩組中位數。先算每題 `(Native − Dry) / Native × 100%`，再取節省率中位數。正值表示節省，負值表示增加。Native 為零時仍保留原始數值，僅排除該題的比例並另列比例樣本數。通過率比較用百分點。

例如，一題 Native 用 10 秒、Dry 用 8 秒，兩邊均通過，時間節省率為 20%。另一題 Dry 只用 2 秒但驗收失敗，保留失敗事實，不能算入耗時改善。若第一題只有 Dry 缺少 token 數，時間比較仍有效。

## 結果保存與重跑

| 逐次 JSON 欄位群組 | 內容 |
| --- | --- |
| 執行識別 | run ID、配對識別、模式、嘗試序號、題號、版本、設定指紋、預定與實際順序、並行上限及重疊 trial |
| 環境 | 實際模型與 effort、工具版本、映像、資源限制、認證方式名稱及可確認的載入情況 |
| 結果 | 狀態、已清理與否、退出碼、原題分數、驗收是否通過、失敗階段及經過濾的原因 |
| 量測 | 單調時鐘耗時、輸入／快取／輸出、來源範圍與缺值原因。工具次數、原生費用按可用性記錄。 |

執行前寫入嘗試識別，啟動後記錄進行中，每次完成後原子更新結果。重新開啟時先核對原始 trial 與殘留容器，能恢復結果就沿用，無法判斷者記為未知。接續執行只處理相同設定下從未啟動的項目。明確重跑建立新嘗試，主報告僅採同一批次同一配對的第 1 次正式嘗試，其他結果另列。重跑不得補入首次缺失的一側。詳見 [LLD 的識別與恢復規則](LLD.md#識別與恢復)。缺少一邊時保留可用原始值和原因，不跨版本或跨題配對。

報告從允許的欄位重建。禁止保存登入資料、提示全文、對話、完整環境、工具輸出及未過濾的錯誤訊息。Harbor 自動產生的日誌和 trajectory 也須在真實登入前檢查，不能只過濾最後的 Markdown。
