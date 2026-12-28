# Native vs Dry Mode 評測系統設計

[需求與驗收條件](README.md) · [目前證據與驗證順序](VALIDATION.md) · [子專案操作說明](../../evaluation/README.md)

2026-12-22 設計基準。**Harbor 使用原題映像，每次啟動 Agent 時另掛載唯讀 Runtime Image。** 同平台的多題、三家 harness 與兩種模式共用工具。每次 trial 的可寫資料獨立。

`7883f18` 的程式仍使用 Hybrid Image、HumanEval 獨立執行器、逐題排程與 JSON 紀錄。下文是目標設計。已驗證範圍及未放行項目見[實測紀錄](VALIDATION.md#runtime-掛載驗證)。

## 執行架構

```mermaid
flowchart TD
    T[Terminal-Bench 官方 Task] --> P[核對題目與環境]
    H[HumanEval 及其他題庫] --> A[Dataset Adapter 按需轉換]
    A --> P
    P --> S[Dynamic Pair-first 排程器]
    S --> G{資源與認證檢查}
    G -->|可執行| J[每次嘗試建立一個 Harbor Trial]
    G -->|受阻或延後| D[(SQLite)]
    J --> C[原題 Agent 容器]
    R[共用 Runtime Image] -->|唯讀掛載| C
    C --> N[NativeAgent 直接呼叫 CLI]
    C --> W[DryModeAgent 透過 dry-worker 呼叫同一 CLI]
    N --> V[原題驗收及容器回收]
    W --> V
    J -->|生命週期事件| D
    V -->|分數與清理結果| D
    D --> Q[進度與離線報告]
    D -->|恢復| S
```

圖中兩條 Agent 路徑每次只選一條。Host 上的 [evaluation](../../evaluation/) 管理獨立 uv 環境、題單、排程與恢復。使用 [Harbor 0.29.0](../../evaluation/pyproject.toml) Python API，每個 attempt 建立一個 Trial，禁止內層重試及自動續跑整個 Job。Drydock 產品 CLI、MCP 和權限規則不變。

## 題單與對照條件

題庫以資料集全名識別。選題時使用 `--suite terminal-bench-2.1` 或 `--suite humaneval`，紀錄與報表沿用全名。程式依題單宣告的取得方式選擇 Harbor registry 或 adapter。新增相同取得方式的資料集版本時，更新題單和固定的雜湊即可。

題單是可追蹤的實驗輸入，只保存實驗本身的資訊：選題方法、題序、排除理由、各題的 task 參照與 Harbor 未記錄的排程資訊（平台、同時容器峰值）。Terminal-Bench 2.1 參照 [Harbor Hub 版本](https://hub.harborframework.com/orgs/terminal-bench/datasets/terminal-bench-2-1/5/readme) `terminal-bench/terminal-bench-2-1@5` 及各題的 Harbor task digest。HumanEval 參照來源 commit、資料校驗值、problem ID、adapter 版本，以及轉換後由 Harbor 計算的 task digest。映像、CPU、記憶體、磁碟、外網、時限與 verifier 一律讀 `task.toml`，題單不重複記錄，避免兩份資料不同步。先固定候選與排除理由，再執行模型。

每個配對的識別資料包含題庫與版本、題號、harness 與版本、實際模型、推理強度、資源、權限、兩組 profile 設定版本、Drydock revision 及評測程式版本。將這些非敏感資料正規化後產生設定指紋。不得把憑證或其雜湊納入指紋。模式和嘗試序號另列。每個 harness 在各題庫內按題序交替優先派送的模式，保存實際執行順序。

兩組都從同一份原題初始狀態建立隔離副本。Native 保留原生預設載入及固定的評測配置，Dry 經正常派工。報告區分「已配置」與「確認有載入」，不可將無法觀察的部分記為零。若官方題目要求特定工具或提供必需的 skill，事先檢查兩邊的可用性。Drydock 正常過濾導致的任務失敗保留為失敗。若是測試環境缺套件或錯誤授權，另列環境失敗。

### 統一 Harbor Task

[Harbor Task](https://docs.harborframework.com/tasks/overview) 是執行器的輸入，也是 Harbor 統一題庫的方式：每題一個目錄，含 `task.toml`、`instruction.md`、`environment/`、`tests/` 與 `solution/`。Dataset 是以 `org/name` 加內容 digest 固定的一組 task。外部題庫由 adapter 一次轉成 task 目錄。evaluation 沿用這套格式與工具，不另建 dataset 管理命令。題單可分頁，排程與報告不假設固定題數。

- **Terminal-Bench** 以 `harbor download terminal-bench/terminal-bench-2-1@5` 取得，核對各題 digest 與題單一致。沿用官方指令、工作目錄、使用者、服務、資源限制與 verifier。將原映像引用解析並固定到相同內容的 digest。缺少預建映像時依官方規格建置並核對結果，不添加評測工具層。
- **HumanEval** 依 [Harbor Adapters](https://github.com/harbor-framework/adapters) 的目錄慣例撰寫 adapter（`adapter.py`、`run_adapter.py`、`templates/`），範本參考 HumanEval 風格的 [evoeval](https://github.com/harbor-framework/adapters/tree/main/src/evoeval)。Harbor 沒有原版 HumanEval adapter。產生的 `instruction.md` 含原 prompt 與固定交付指示，`solution/solve.sh` 放原參考解，只供 oracle 驗收。與 evoeval 唯一刻意的差異是 [Separate Verifier](https://docs.harborframework.com/tasks/separate-verifier)：evoeval 在 Agent 容器內跑測試，這裡只傳遞 `/app/completion.py` 到不含 Runtime 與登入資料的 verifier，原始測試、entry point 與評分腳本只在 verifier 端。報告標註為代理操作下的子集，不能視為官方完整 pass@1。
- **新題庫** 優先沿用原生 Harbor 格式，否則依 Harbor Adapters 的做法轉換。若無法保留原題測試或隔離限制，標為受阻。
- **檢查**：Terminal-Bench 與 adapter 產物都以 `harbor lint` 檢查格式，再由 evaluation 核對 digest 與題單一致。不一致時停止，不自動更新題單。

## 共用 Runtime Image Mount

| 資源 | 包含內容 | 生命週期 |
| --- | --- | --- |
| Task Image | 原題 OS、依賴、資料與初始檔案 | 按需取得，依官方 digest 重用。不可僅因 Dockerfile 的 FROM 相同就合併 |
| Runtime Image | 三家原生 CLI、Drydock wheel、獨立 Python、必要的 loader、函式庫及共用計時器 | 按目標平台、ABI 與工具版本建置或下載一次，使用不可變 digest，無登入狀態 |
| Agent Container | 一份 Task Image 加一份 Runtime 唯讀掛載，僅該家專用執行狀態 | 每次嘗試新建，保存必要結果後移除 |
| Verifier | 原題指定的 shared 或 separate 環境 | 獨立 verifier 不繼承 Runtime 或認證。共用環境必須先證明認證不可讀 |
| Login Container | 可信 Linux 環境及指定原生登入工具 | 使用者執行 `init` 登入或重新授權時才存在，用完即刪，禁止執行題目 |

例如 v1 十題 Terminal-Bench 使用十個不同的官方 amd64 映像。若 ABI 均相容，可共用一份 amd64 Runtime，三家兩模式共 60 個 Agent trial，額外的每題 Hybrid Image 數為零。HumanEval 選定 arm64，須另備相容 Runtime。容器數量另計 verifier 與服務。

**Runtime 內容**。CLI 在 Runtime Image 內安裝，執行時卻是掛載到題目容器內，使用題目映像的 glibc。v1 與整個 Terminal-Bench 2.1 的題目映像都是 glibc 系統（最舊為 Debian bullseye 的 glibc 2.31），沒有 Alpine，所以 Runtime 不打包 glibc，也不需要 Node。

| 元件 | 版本 | 取得方式 | 執行期依賴 |
| --- | --- | --- | --- |
| Claude Code | 2.1.357 | 官方 `install.sh`，以參數指定版本，腳本依官方 manifest 核對 sha256 | glibc 2.17 以上 |
| Codex | 0.179.0 | 官方 `install.sh` 加 `--release`，腳本依 release digest 核對。保留安裝目錄結構，讓它找得到附帶的 `rg`。附帶的 `bwrap` 在 full access 下不使用 | 靜態連結 |
| agy | 1.6.3 | 官方腳本無法指定版本，改下載 GitHub release 的 `agy_cli_linux_{x64,arm64}.tar.gz`，核對 release 公布的 sha256 | glibc 2.26 以上 |
| Python | 3.14.8 | `uv python install`，使用不依賴系統函式庫的 python-build-standalone | glibc |
| Drydock | 本 repo revision | 由本 repo 建置的 wheel，裝進上述 Python 的 venv | Python |

在 Debian 建置階段依序安裝上表，全部放在 `/opt/drydock-eval` 下，因為 venv 與安裝連結會記錄絕對路徑，必須和掛載位置一致。安裝後的執行檔與連結不得指向建置時的 HOME。最終映像只含該目錄內容，amd64 與 arm64 各建一份。三家 CLI 都會自我更新，Runtime 唯讀，執行時以各家設定關閉自動更新。版本或來源變更時另建新 Runtime。

**掛載方式**。使用 Docker [Image Mount](https://docs.docker.com/engine/storage/#image-mounts) 及 [Harbor environment.mounts](https://docs.harborframework.com/jobs/configs)。Runtime 直接出現在 Agent 內的 `/opt/drydock-eval`，無須啟動工具容器。安裝與下載均在計時外完成。啟動前檢查 containerd image store、Compose、目標架構、路徑衝突、執行權限和動態相依性。Host 架構不能代替 Task 架構。預檢失敗時列出原因，不自動切換 Docker 設定、改掛可寫 Volume 或改建 Hybrid Image。

**共用邊界**。只對被測程序設定工具搜尋路徑，避免覆蓋原題 Python、系統函式庫、全域 PATH 或 ENTRYPOINT。工具目錄唯讀，cache、HOME、profile 和 workspace 逐次隔離。映像不得包含題目答案、設定密鑰或 OAuth。唯讀限制寫入，無法阻止同身分程序讀取秘密。

**回收**。完成後移除容器及私有暫存，保留可重用的映像。續跑先核對兩份 digest 和平台，缺失時僅按原身分取得。磁碟不足時暫停新派工，禁止對使用者共用的 Docker 資源執行全域 prune。映像快取上限與回收政策另議，不影響已保存的結果。

## 以題目與模式排程

**Pair 決定優先順序，Trial 決定派工，Attempt 是一次實際嘗試。** 依題單順序輪替 Claude、Codex、agy，奇數題 Native 優先，偶數題 Dry 優先。篩選或續跑保留原序號。每次有資源釋放，依次選出已開啟配對的另一模式、當前題下一對、後續已就緒題目。跳過暫時無法執行者，沒有整對或整題等待屏障。

以下假設每筆峰值一個容器、同來源雙模式已通過預檢。表格每列為一次回收後的狀態。

| 事件 | Slot 1 | Slot 2 |
| --- | --- | --- |
| T01 開始 | Claude Native | Claude Dry |
| Claude Dry 先結束 | Claude Native | Codex Native |
| Claude Native 結束 | Codex Dry | Codex Native |
| Codex Native 結束 | Codex Dry | agy Native |
| Codex Dry 結束 | agy Dry | agy Native |
| agy Dry 結束且 T02 已就緒 | T02 Codex Dry | T01 agy Native |

- 全機最多兩個評測容器和兩個 trial。依實際同時存在的 Agent、sidecar、verifier 及其他輔助容器預留峰值。兩容器任務獨占，峰值未知或大於二則受阻。單槽模式排除其他批次重疊。計時期間禁止安排會干擾量測的建置。
- 僅在兩模式可安全使用同一訂閱、隔離 refresh 且並行測試通過時，允許同一對同時執行。未驗證並行能力時按來源互斥，其他家可補位。若單筆隔離也不成立，兩模式皆受阻。
- 限流後保留已送出結果，暫停該來源，未送出者延後，其他家可繼續。全部來源限流時保存進度退出。記錄每筆排隊時間、起訖、實際重疊時長與同對是否並行，負載不同須標記。不同並行設定分開統計。

## Harbor 如何啟動兩種模式

依 [Custom agents](https://docs.harborframework.com/agents/custom-agents) 的 installed agent 介面，由 Host 的 Harbor 載入 `drydock_eval.agent:DryModeAgent`。Host 端安裝 Harbor 不會將 dry-worker 或原生 harness 安裝進題目容器。

1. **確認掛載**。在安裝階段核對 Task 與 Runtime 實際身分、唯讀掛載、工具版本和能力。兩模式從同一份 Runtime 解析指定 CLI，禁止即席安裝。
2. **Native**。`NativeAgent` 直接執行原生非互動 CLI，保留原生載入行為，核對 argv、模型、推理強度及工具權限。
3. **Dry**。在容器內以 agent 帳號啟動 `dry-worker start --backend <backend> --input-format json --json`。是否加 `--worktree <task-dir>` 由各家 backend 定義決定，見下方 Codex 段落。經 stdin 傳遞原題及必要路徑。Native 取得相同題目和同一句路徑說明。Harbor 模型識別字須對應原生 CLI 可接受的模型名稱，明確核對解析後的模型與 effort。
4. **工作目錄**。[Runner](../../src/drydock_agents/core/runner.py) 建立私有 workspace。`--worktree` 是額外的寫入授權，不是工作目錄。不能假設 worker 的 cwd 等於題目目錄，亦不能假設每一題都在 `/app`。先以無憑證環境驗證讀取、寫入和必要命令。交付成果須出現在原題要求的位置。禁止透露測試答案、調低驗收標準，或繞過該家設定中的 sandbox 與容器邊界。

**Codex 以容器為邊界**。Codex 在 Linux 以 bubblewrap 建立 user namespace，再安裝 seccomp 過濾器來隔離命令。Docker 預設的 seccomp 擋掉建立 namespace，sandbox 起不來，官方文件也指出這點，並建議把容器當安全邊界，在容器內以 `danger-full-access` 執行（[Agent approvals & security](https://learn.chatgpt.com/docs/agent-approvals-security.md)）。評測採用此做法：

- 兩模式共用同一份 Codex 設定：`sandbox_mode = "danger-full-access"`、`approval_policy = "never"`、`web_search = "disabled"`。搜尋由 OpenAI 服務端執行，容器白名單管不到，所以明確關閉。設定納入設定指紋。
- Native 在題目目錄執行 `codex exec --skip-git-repo-check --json`，輸出按 JSONL 解析。argv 不加 bypass 旗標，權限只由設定決定。
- Dry 不帶 `--worktree`。Drydock 只在 Codex 原生權限為 read-only 或 workspace-write 時才能劃出可寫範圍，遇到 full access 會拒絕（[workspace_access.py](../../src/drydock_agents/adapters/codex/workspace_access.py)）。不帶時 Drydock 不加任何 sandbox 參數，Codex 依 profile 設定執行。Drydock 產品不為評測修改。
- **兩模式的工具權限相同，由共用設定範本決定。** Claude Code 用 `permissions.defaultMode = "bypassPermissions"`，agy 用 `toolPermission = "always-proceed"`，Codex 用上述 full access。`claude -p` 遇到需要同意的操作會直接拒絕，未統一前 Native 無法寫檔，結果不可比。Drydock 仍會替 Dry 加上自己的權限參數，記錄在配對的 `dry_permission_flags`；每次執行記錄被拒次數，harness 沒有提供時為缺值。
- Claude Code 與 agy 的權限在工具層，不需在容器內再建 namespace，暫時保留 `--worktree`。各家實測若遇到同樣問題再比照處理。
- 報告註明：兩模式的 Codex 都沒有原生 sandbox，隔離由容器負責。Codex 的 Dry 數據代表「不帶 `--worktree` 的 Dry」，不含 workspace access 的 `codex app-server` 權限查詢，該查詢另外量測並附註。Drydock 在無 sandbox 時仍可能把 "permission denied" 標為疑似 sandbox 失敗，不得據此歸因。
5. **回傳與驗收**。由兩組相同的容器內計時器記錄耗時。將可取得的 token 數回填 Harbor AgentContext。保存命令狀態、耗時及 verifier 結果。派工回傳 completed 仍須經原題驗收。

HumanEval 共用兩種啟動策略，每題只取一份 completion，預先固定兩組一致的輸出擷取規則。不得自動修補模型答案。測試函式與參考解不交給模型，產生的程式只在隔離環境測試。[HumanEval 原始專案](https://github.com/openai/human-eval) 提供題目及評分參考。

[Harbor Cookbook](https://github.com/harbor-framework/harbor-cookbook) 的 simple-task 可驗證容器與 verifier 接線，skills 可用於確認載入差異，multi-reward 可參考報表組織。這些是整合測試素材，不納入正式 15 題，也不修改 Terminal-Bench 原始 reward。

## 認證與生命週期

**授權由使用者負責，`init` 只由使用者觸發。** `init --harness H` 建立 `~/.drydock-eval/<backend>/`，啟動無題目的 Login Container，使用者在 Host 瀏覽器完成原生 OAuth，登入資料只寫入該目錄，容器結束即刪除，最後顯示登入狀態。Codex 例外：直接在 Host 以暫時的 `CODEX_HOME` 執行瀏覽器登入，避免啟用裝置代碼登入，見 [TASK-005](TASK-005-codex.md)。登入後由使用者執行 `init --harness H --check` 確認：以新容器唯讀掛入該目錄、複製到 tmpfs，顯示是否登入、登入方式與訂閱類型（不含 email），由使用者判斷。這和 trial 使用登入資料的方式相同，所以通過即代表登入可帶進 trial。`init` 不自動驗證或切換登入資料；trial 從該目錄複製登入資料，只在 harness 更新 token 後寫回登入檔；目錄不存在時提示先執行 `init`。

**訂閱制只有使用者本人的帳號，共用的是該帳號下另外為評測登入的一份登入資料。** 不重用日常登入，評測結束後只撤銷這份登入，不影響使用者平常的使用。各家撤銷單一登入的方式在對應 TASK 實測。每個 trial 單獨建立執行狀態。Host 的 `~/.drydock-eval/<backend>/` 只保存這份評測登入資料或安全儲存引用。Native 與 Dry 的執行時 profile 都只建立在 trial 容器內，Host 上不建立，見下節。

[profiles.py](../../src/drydock_agents/core/profiles.py) 從 OS 帳號決定路徑，會檢查私有目錄的擁有者與權限，並清除部分環境變數。容器啟動時應確認實際 UID、帳號家目錄和私有目錄權限。單純覆寫 HOME 或把 Harbor 的原生認證參數傳給自訂 Agent，均不足以證明 Dry 使用了訂閱。

### 容器內的 profile

以下三種資料分開放。執行結果另放在 evaluation 的執行目錄，見 [結果保存與重跑](#結果保存與重跑)。

| 資料 | 位置 | 內容 |
| --- | --- | --- |
| 設定範本 | evaluation repo，納入版控 | 各家共用的原生設定，例如 Codex 的 `config.toml`：sandbox 與核准設定、`web_search`、模型、effort、關閉自動更新。不含秘密，雜湊納入設定指紋 |
| 評測登入 | Host `~/.drydock-eval/<backend>/` | 使用者執行 `init` 登入產生的資料，複製進 trial 使用。harness 更新過的 token 會寫回此處。此目錄不放結果或日誌 |
| 執行時 profile | trial 容器內 | 設定範本、登入資料副本，以及 harness 寫入的 session 與日誌，隨容器丟棄 |

**容器名稱一律以 `drydock-eval-` 開頭**，方便與使用者的其他容器區分：

| 容器 | 名稱 |
| --- | --- |
| Terminal-Bench trial | `drydock-eval-<32 碼 ID>__env-main-1`，網路代理為 `…__env-harbor-docker-egress-control-sidecar-1`；`__env` 之後由 Harbor 命名 |
| HumanEval | `drydock-eval-humaneval-agent-<ID>`、`drydock-eval-humaneval-verify-<ID>` |
| `init` 登入與 `--check` | `drydock-eval-login-<harness>-<ID>`、`drydock-eval-check-<harness>-<ID>` |

Native 與 Dry 是不同 trial、不同容器，各自只建立該模式的目錄。以下路徑都在容器內，`/home/agent` 是容器內 agent 帳號的家目錄。以 Codex 為例，Native 用原生預設的 `/home/agent/.codex/`，Dry 用 `/home/agent/.drydock-agents/codex/`，由 Drydock 設定 `CODEX_HOME`。Claude Code 與 agy 依各自的原生位置與 [profiles.py](../../src/drydock_agents/core/profiles.py) 的對應目錄，細節在 TASK-004（Claude Code）、TASK-006（agy）實測。兩邊設定由同一份範本產生，登入資料從同一個唯讀來源複製。

每個 trial 在計時外依序：

1. **建立帳號**。Harbor install 階段以 root 在容器可寫層建立 `agent` 帳號，不修改題目映像。v1 題目映像都沒有非 root 帳號，而 Drydock 以 `pwd.getpwuid` 取得家目錄，只指定 UID 不夠。
2. **家目錄掛 tmpfs**。`/home/agent` 掛成擁有者為 agent、權限 `0700` 的 tmpfs，profile、登入副本、session 與日誌都只在記憶體，符合 Drydock 對私有目錄的要求。Docker tmpfs 預設 `noexec`，而 Codex 會在 `CODEX_HOME` 建立輔助執行檔，須明確允許執行，實測確認。
3. **寫入 profile**。建立該模式的目錄（`0700`），寫入設定範本，複製登入資料。Dry 不放 Drydock 偏好檔 `/home/agent/.drydock-agents/config.toml`，模型與 effort 由 evaluation 在兩模式明確傳入，再由 doctor 核對實際值。
4. **執行**受測模式。
5. **驗收前清理**。結束 agent 帳號所有程序，刪除整個家目錄。

**更新後的 token 寫回 Host。** access token 過期時，harness 會在容器內換發新 token，舊的 refresh token 隨即失效。若不寫回，Host 只剩失效的登入，下一個 trial 就會登入失敗（2026-12-27 Claude Code 實測）。因此每個模式結束時，不論成功、失敗或逾時：

1. 停止容器內 agent 帳號的所有程序，取出該模式 profile 的登入檔，再清空 `/home/agent`。
2. 登入檔經 `docker exec` 的 stdout 交給 Host 程式，不掛載 Host 目錄，也不寫入日誌或紀錄。
3. Host 檢查後才以原子替換寫回（`0600`）：內容有變、結構與原檔相同（只有各家 TASK 註明的顯示用欄位可以增減）、token 不為空、到期時間比原檔晚，且原檔在執行期間沒有被其他登入改過。任一項不符就保留原檔，並回報 `login_not_saved`。
4. 驗收前掃描容器：停止 agent 程序、清空 `/home/agent` 與其他 tmpfs 內 agent 帳號的檔案後，以新舊 token 比對容器日誌與 `docker export` 的內容。發現殘留或掃描失敗時不驗收、不保留 trial、不派送下一個模式，記錄 `credential_residue` 或 `credential_scan_failed`。
5. 下一個模式重新讀取 Host 的登入資料。

只寫回登入檔，不寫回設定、session 或其他檔案。容器內的命令和 harness 是同一個身分，理論上能竄改登入檔；上述檢查只能擋下損壞或被清空的內容，這是已接受的限制。各家登入檔與欄位由各自的 TASK 實作。

### 各家策略

| Harness | 已知限制 | 優先驗證方式 |
| --- | --- | --- |
| Claude Code | [Harbor 認證解析](https://docs.harborframework.com/agents/agent-auth-resolution) 列出 `CLAUDE_CODE_OAUTH_TOKEN`。內建 adapter 可選擇 OAuth，但 Drydock 過濾此外部變數。 | Login Container 透過 `claude auth login` 驗證 Linux 專用登入，兩模式分別核對。不得移除產品的環境過濾。 |
| Codex | Harbor 0.29.0 內建 adapter 可指定 `CODEX_AUTH_JSON_PATH`，會上傳至容器的 `/tmp/codex-secrets/auth.json`。上傳檔案與唯讀掛載的生命週期不同。 | 在 Host 以暫時的 `CODEX_HOME` 執行 `codex login` 與檔案儲存，不使用裝置代碼登入。評測只允許專用 `auth.json` 唯讀來源。若需寫入則只在 tmpfs 建立私有副本。只有上傳路徑、更新位置與日誌符合隔離條件時才重用內建流程。核對登入類型為 ChatGPT 訂閱。 |
| agy | [原生登入可能依賴 OS keyring](https://antigravity.google/docs/cli/troubleshooting/)。不能假設 macOS 的 token 檔可以直接在 Linux 使用。 | 在專用 Linux 登入容器試驗 `agy login --no-browser`，把最少必要狀態保存至外部專用儲存，立即移除登入容器。後續只讀掛載。若需要不可攜的金鑰圈或只能使用 API Key，標記受阻。 |

### 每輪的安全檢查

| 階段 | 必須符合的條件 |
| --- | --- |
| 建置與登入 | 建置內容、Dockerfile、映像層、命令列、持久化環境設定和 Git 均無 token。禁止對已登入容器執行 commit。登入環境與執行公開題目的環境分離。 |
| 注入前 | 只提供該家必需資料。檔案來源唯讀，拒絕整個家目錄、其他 harness 及日常 profile。檢查訂閱與工具使用條件。禁止自動選用 API Key、付費 gateway 或其他付款方式。 |
| 可寫狀態 | 需要 refresh 時，將認證副本與其暫存、替換路徑都放在單輪專用 [tmpfs](https://docs.docker.com/engine/storage/tmpfs/)。核對實際掛載及 swap 風險，不依目錄名稱猜測。認證更新需獨占來源，禁止兩個模式競相回寫。 |
| Agent 帳號 | 三家兩模式都以同一個非 root 的 agent 帳號執行（Harbor `[agent] user`），容器加 `no-new-privileges`，讓 sudo、setuid 與帶 capability 的執行檔無法升權。題目目錄在 Agent 階段前改為該帳號擁有。維持 Docker 預設 seccomp，不加 capability。v1 十題 Terminal-Bench 的產物都在 `/app`，說明、映像與測試皆不需要 root，也不檢查檔案擁有者。官方以 root 執行，報告註明通過率可能因此與官方排行榜不同。 |
| 執行及評分 | Agent 執行期間，模型的命令與 CLI 同一身分，讀得到憑證。這是已接受的限制，Harbor 也相同（[#4838](https://github.com/harbor-framework/harbor/issues/4838)）。外洩防線是網路：Agent 階段使用 `network_mode = "allowlist"`，`allowed_hosts` 只列該家 harness 必要主機與題目說明需要的主機，一律用精確主機名稱，不用涵蓋共用雲端服務的萬用字元。主機清單未經實測固定前，只准執行假憑證測試。 |
| 白名單的範圍 | Harbor 的 sidecar 與 agent 容器共用網路環境：TCP 一律轉給 gost 代理，依 SNI 或 HTTP Host 比對白名單；放行本機位址、`resolv.conf` 的 DNS、ICMP，以及帶 gost mark 的封包；其他非 TCP 拒絕。非 root 帳號無法替封包設定 mark。DNS 仍可夾帶資料，這是已接受的殘餘風險，評測後撤銷登入以限縮影響。sidecar 計入容器峰值。 |
| 驗收前 | Harbor 在同一個容器內執行原題的 `tests/test.sh`，再把 `/logs` 複製到 Host 的 trial 目錄讀取 reward。`test.sh` 是原題的固定腳本，不會讀憑證；會讀憑證的只有 Agent。要防的是 Agent 留下的東西：仍在執行的背景程序（驗收階段沿用原題網路設定，不再受白名單限制），以及複製到 `/app` 或 `/logs` 的憑證副本（會隨 Harbor 複製進 Host 的結果）。因此 Agent 結束後先結束 agent 帳號的所有程序並刪除 `/home/agent`，才開始驗收。複製回 Host 的內容只留必要結果：`agent.exclude_logs = ["*"]` 不帶回 `/logs/agent`，`verifier.include_logs` 只留 `reward.txt`、`reward.json`、`ctrf.json`，題目不宣告 artifacts。Harbor 自己寫的 `result.json`、`exception.txt`、`trial.log` 在 agent 命令失敗時會含 agent 的 stdout/stderr，因此結束後掃描整個 trial 目錄（篩選後只剩幾個小檔案）。Harbor 只在 `auto_mounting=True` 時把輸出目錄綁定到 Host，預設關閉；評測不開啟，agent 容器不得有任何 bind mount。 |
| 清理與更新 | 回收子程序、移除容器與臨時資源，再檢查殘留。處理成功、失敗、逾時、取消與異常退出後的恢復。除更新後的登入檔依[容器內的 profile](#容器內的-profile) 寫回外，禁止把容器變更寫回 Host。登入失效且無法更新時，要求重新授權。評測結束後撤銷該次評測登入。 |

**每輪做的事與一次性證明**。上表的條件分兩種落實方式，避免每輪重複證明同一件事：

- 每輪：以設定落實並用 `docker inspect` 核對，不另跑探測。執行前只核對各 CLI `--version` 等於版本清單，Runtime 以 digest 記錄在結果中，不逐檔比對 repo 與 Runtime 的內容；修改 sandbox 檔案後由使用者重建 Runtime。非 root agent 帳號、`no-new-privileges`、不加 capability、allowlist 網路、`/home/agent` 為 tmpfs、沒有 bind mount、Task 與 Runtime digest、image 掛載 RW=false。驗收前結束 agent 程序並刪除 `/home/agent`。結束後由 Harbor 移除容器，再掃描 Host 的 trial 目錄。容器與 sidecar 以標籤追蹤，異常結束後由 `--recover` 移除。
- 一次性：每份 Runtime 與平台以假憑證跑一次邊界檢查，通過並記錄後，才允許該 Runtime 執行 live。內容為 sudo 與 setuid 無法升權、無法設定封包 mark、偽造 SNI 與未列主機連不到、刻意外洩的假值會被抓到（隔離反例），以及錯誤、逾時、取消後的清理與殘留。[Docker stop 後仍可保留可寫層](https://docs.docker.com/reference/cli/docker/container/run/#clean-up---rm)，所以這次檢查另掃描映像、一般可寫層與日誌。不得靠正式題目來驗證真實憑證是否會外洩。Runtime、Harbor、Docker 或安全設定改變時重跑。

## 計算口徑

**時間**。同一單調時鐘起於被測 CLI 啟動前，止於該程序退出且完整輸出讀取完畢。Dry 包含 dry-worker 自己的啟動、版本與權限預檢、harness 執行和回覆驗證。Codex 的 Dry 不帶 `--worktree`，所以不含 workspace access 的權限查詢，見 [Codex 以容器為邊界](#harbor-如何啟動兩種模式)。另列環境建置、登入、資料準備及官方評分。Harbor agent_execution 與 Drydock metadata.elapsed_s 可作診斷，但不得在兩組混用不同的計時起點。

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

執行資料都放在 `evaluation/.eval-run/`（權限 `0700`，列入 `evaluation/.gitignore`），與只放登入資料的 `~/.drydock-eval/` 分開：

| 路徑 | 內容 |
| --- | --- |
| `evaluation.db` | SQLite，唯一狀態來源 |
| `leases/` | 租約 |
| `trials/` | Harbor 的 `trials_dir`，暫存 |
| `retained-trials/` | 掃描通過後保留的失敗 trial |
| `boundary/` | 一次性邊界檢查紀錄 |
| `sources/` | `harbor download` 下載的原題目錄，例如 `sources/terminal-bench-2-1/<task>/`，只供 `--source` 使用 |

放在 evaluation 專案內，跟著該專案的程式與設定走，根專案不需要知道它。`sources/` 的內容由 manifest 固定版本，執行前以 `source_sha256` 與 `verifier_sha256` 核對，刪除後可重新下載。結果跟著 checkout 走，刪除 worktree 前先匯出需要的報告。租約只存在該 checkout，因此預約前另查 Docker 是否有任何 checkout 留下、帶 evaluation 標籤的容器，有則不派工，避免兩個 checkout 同時占用 Docker。

`evaluation.db` 是唯一狀態來源。由生命週期 callback 交易式更新進度、量測和租約。每筆結束即保存，進度及部分報告隨時從資料庫重建。Markdown、CSV 和 JSON 只作匯出，不依靠報告或檔案存在與否推斷是否已派工。

Ctrl+C 停止新派工，取消未啟動的準備工作。已開始的任務依原時限完成，接著驗收、保存並回收。異常退出先盤點殘留資源。無法判定是否已送出的工作記為 unknown，不自動重送。明確重跑追加嘗試，只在附錄呈現。詳見 [LLD 的識別與恢復](LLD.md#識別與恢復)。

只留重建報告與判定可比性所需的設定、原始量測、分數及原因碼。禁止保存登入資料、提示全文、對話、完整環境、工具輸出及未過濾的例外。Harbor 暫存與日誌須在真實登入前通過殘留檢查。

Harbor 的 trial 目錄是暫存區：驗收正常完成的 trial（不論 reward 是 1、0 或部分分數）讀出結果、掃描後刪除；答錯是模型的結果，不是框架的問題，分數已記在資料庫。執行出問題的 trial（Harbor 例外、agent 出錯或逾時、取消、驗收未產生 reward）在掃描確認沒有憑證後保留，放在 `evaluation/.eval-run/retained-trials/`，資料庫記下路徑，供除錯使用；其中的 `exception.txt`、`trial.log` 可能含 agent 的輸出，只供本機查看，不納入報告或匯出。保留的目錄不作為進度判斷依據，可隨時手動刪除。掃描未通過時一律刪除並記為 `blocked:credential_isolation`。
