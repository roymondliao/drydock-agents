# 手動清理 worker 聊天記錄的低階設計

八項任務已完成。[整合驗收](ACCEPTANCE.md) · [需求](README.md) · [系統設計](SYSTEM_DESIGN.md) · [原生驗證](VALIDATION.md) · [任務依賴](#任務依賴)

## 派工與交接

每份 Task 都是進入點。worker 先讀對應 Task、本節、[內部契約](#內部契約)與該 Task 引用的設計段落。產品行為以[需求](README.md)為準，共用流程見[系統設計](SYSTEM_DESIGN.md)，原生輸出與證據範圍見[驗證紀錄](VALIDATION.md)。若已整合的前置介面與文件衝突，附上檔案、符號與差異回報。不要在各 adapter 各造一份替代契約。

### 主派工者準備

- 在指定的 checkout 核對本目錄四份共用文件、當次 Task 和所需原始碼均可讀，並核對前置任務的程式與測試確實已整合。獨立 worktree 只含建立時的 Git 版本，未追蹤文件及未提交的前置變更須另外同步。不能只依賴 depends_on 或口頭宣告完成。
- 依 [WorkerRequest](../../src/drydock_agents/core/schemas.py) 傳入 task、context、requirements。task 寫明任務編號、絕對 checkout 路徑、Task 檔及交付物。context 提供基準 revision、額外同步的檔案、前置介面與測試結果。requirements 指定本次可改檔案、驗收清單、工作目錄、測試命令與回報格式。不要假設新 session 能看到主對話。
- 每輪另給 workspace_access.worktree。依環境提供必要的 runtime_dirs、temp_dir 與 test_argv。下列各 Task 的測試命令相對於 checkout 根目錄，以同一解譯器和參數組成 argv。獨立 worktree 若沒有 .venv，由主派工者提供可用解譯器絕對路徑，確認匯入的是該 worktree 的 src；不可誤測主 checkout。未授予額外命令時由主派工者執行其他檢查。
- 003、004、006 取同一份已整合 001、002 的基準，可各自開發。各自只寫所屬 adapter 與測試，註冊集中於 007。005 接續 004 的實際變更。007 須同時看到三家的完成版本。008 使用 007 整合後的 checkout。
- worker 在 answer 回報改動、公開符號、實際測試命令及結果、未驗證項與阻礙，在 artifacts 列出產出檔案。主派工者核對 diff、測試及交接符號後才更新狀態。原生刪除測試只用隔離資料。沒有真實原生執行證據時，分開標示替身測試與未測項。

### 共用介面由誰交付

下列介面由上游先交付並測試，下游直接使用。Python 模組路徑相對於 src/drydock_agents。

| 交付者 | 供下游使用的介面 |
| --- | --- |
| 001 | `core.cleanup` 定義下節型別，含 `ProfileHandle(path: Path, fd: int, key: ProfileKey)`。提供 `parse_window(raw, started_ns) -> Window`、`select_backends(requested, supported) -> tuple[str, ...]` 和 `async run_cleanup(window, selected, *, cleaners, profiles, ui, dry_run) -> CleanupReport`。報告含每家摘要與 exit_code。 |
| 001 → 002 | 001 定義 ProfileAccess protocol。同步方法 `open(backend)` 和 `exclusive(key)` 均回傳非同步 context manager，進入後取得 ProfileHandle。002 在 `core.profile_lock` 實作 `AccountProfiles()`，另以 `shared(path)` 給 Runner。由 007 注入 AccountProfiles，001 不反向匯入 002。 |
| 002 → 004、006 | `core.profiles.apply_profile(command, backend, profile_path) -> Command` 提供原生程序隔離。adapter 不自行組合繼承環境。 |
| 003、005、006 → 007 | 各家 cleanup 模組提供 `ClaudeCleaner()`、`CodexCleaner(executable: str)`、`AgyCleaner(executable: str)`。遵循下節 scan 與 execute。execute 為 async generator，直接 async for，勿先 await。 |
| 004 → 005 | `CodexCleaner.scan` 與 `cleanup_protocol.py` 的 `async list_threads(client) -> tuple[ThreadRecord, ...]`。ThreadRecord 含 id、父 ID、source、archived、updatedAt、status 和 ephemeral。提供 `build_groups(records)`，回傳以根 ID 索引的完整樹，含近期與封存成員。005 重用同一建樹及篩選邏輯，核對刪除結果時用未按期限過濾的列表。004 尚不註冊或執行刪除。 |
| 001 → 007 | `cleaners` 是 backend 名稱到零參數 factory 的映射，逐家延遲建立。007 在 factory 內解析所需 executable，缺少一家不阻擋其他家。UI protocol 提供同步 `show_preview(summary)`、`confirm() -> bool`、`show_result(report)`。confirm 回傳 False 表示拒絕，無終端或 EOF 拋 EOFError，中斷保留 KeyboardInterrupt。Core 呼叫前兩者，CLI 顯示最終報告。 |

## 入口與檔案分工

`dry-worker cleanup --older-than 30d --backend agy --dry-run` 和正式執行走同一條掃描路徑。一次呼叫只有一個截止時間、一份記憶體內的計畫、至多一次確認。第二次呼叫重新掃描。清理不進入 `Runner.run()`，不建立 workspace、模型請求或可供續接的 task。

下表路徑相對於 [src/drydock_agents](../../src/drydock_agents)。新增的名稱均為實作契約草案。

| 位置 | 修改 |
| --- | --- |
| [interfaces/cli.py](../../src/drydock_agents/interfaces/cli.py) | 增加 Typer 命令、兩層 help、確認與摘要。呼叫 `asyncio.run()`，用 `typer.Exit` 傳回清理結果。 |
| 新增 `core/cleanup.py` | 放置下列型別、期限與選擇規則、兩階段協調器及結果彙整。由入口注入清理 adapter 與 UI 回呼。 |
| [core/profiles.py](../../src/drydock_agents/core/profiles.py) | 抽取共用的 profile 路徑檢查與 `Command` 環境覆寫，保留 `select_profile()`、`profile_command()` 對現有呼叫者的介面。 |
| 新增 `core/profile_lock.py` 及修改 [core/runner.py](../../src/drydock_agents/core/runner.py) | 共用目錄描述符與鎖。Runner 僅持有派工共享鎖，不執行掃描。 |
| [adapters/__init__.py](../../src/drydock_agents/adapters/__init__.py) | 在 `BACKENDS` 旁註冊 `CLEANERS`。共用 backend 名稱與 executable，不擴充派工用的 `Adapter` protocol 或 `BackendInfo`。 |
| 各家新增 `adapters/<backend>/cleanup.py` | 管理原生格式、群組辨識、重新驗證、刪除與結果核對。Codex 的 stdio 交換可獨立置於 `adapters/codex/cleanup_protocol.py`。 |

Core 不匯入 adapter 實作。CLI 建立 registry 後傳入協調器。Claude 的清理只讀寫指定資料檔，不需要安裝 claude 執行檔。Codex 與 agy 才解析原生 executable。沿用 [Discovery.resolve](../../src/drydock_agents/core/discovery.py) 以絕對路徑啟動指定工具，在 Core 完成選擇後使用未套用派工啟用清單的 Discovery，避免停用的 worker 無法清理。

## 內部契約

下列為型別摘要。以 frozen dataclass、tuple 和 frozenset 表達計畫，欄位不帶對話標題、prompt、回覆或原生錯誤全文。欄位名稱中的 ns 均為 UTC Unix 奈秒。

```python
@dataclass(frozen=True)
class Window:
    days: int
    started_ns: int
    cutoff_ns: int

@dataclass(frozen=True)
class ProfileKey:
    backend: str
    device: int
    inode: int

@dataclass(frozen=True)
class Candidate[T]:
    root: UUID
    members: frozenset[UUID]  # includes root
    latest_ns: int          # latest possible activity at source precision
    estimated_bytes: int | None
    evidence: T             # immutable, adapter-private, repr=False

@dataclass(frozen=True)
class Plan[T]:
    profile: ProfileKey
    window: Window
    groups: tuple[Candidate[T], ...]
    notices: tuple[Notice, ...]

class Cleaner[T](Protocol):
    async def scan(self, profile: ProfileHandle, window: Window) -> Plan[T]: ...
    def execute(self, profile: ProfileHandle, plan: Plan[T]) -> AsyncIterator[GroupResult]: ...
```

- `ProfileHandle` 只在開啟期間提供 path、fd、key。計畫只保存 key。執行期透過 backend 找回產生計畫的 cleaner，拒絕 profile、期限或 adapter 不符的計畫。由泛型包裝物件綁定同型別的 cleaner 和 plan，避免在 Core 解讀 evidence。
- `Notice` 保存 backend、原因代碼、受影響組數（未知用 None）及是否使本次不完整。說明由固定文字表產生。近期、恰好到期與未納入的共用快照屬正常保留。掃描不完整、無法辨識、權限不足及候選衝突要能區分。
- `GroupResult` 保存 root、outcome、reason、removed_items、remaining_items、reported_bytes。後三項無可靠資料時為 None。outcome 為 deleted、skipped、failed 或 unknown。部分刪除算 failed 並保留進度。無法確認有無刪除算 unknown。另記錄尚未處理的剩餘組數，不能視為已刪。
- Claude 以主 UUID 計一組，所有關聯檔案放在 evidence，members 只需主 ID。Codex、agy 的 members 包含完整後代。各組不得重疊。原生後代數及已移除檔案數與主對話筆數分開顯示。

## 期限、選擇與確認

1. CLI 進入命令時以可注入的 `time.time_ns()` 取一次時間。以 ASCII `[1-9][0-9]*d` 完整匹配原始字串。先限制數字長度再轉 int，拒絕早於可表示 UTC 日期下限的計算。使用整數 `cutoff_ns = started_ns - days * 86400 * 10**9`。分類只比較 `latest_ns < cutoff_ns`。分秒截斷值取區間末端，例如秒值 s 的上界為 `(s + 1) * 10**9 - 1`。時間不明不可執行。
2. `--older-than` 是必填 Typer option，缺值、錯誤格式、未知 backend 在存取 profile 前退出 2。沿用 `main()` 的 UsageError 處理，確認缺參數的訊息也有範例。根命令的 cleanup 短說明、子命令的 help 與 epilog 包含 `7d`、嚴格早於、預覽及單一 backend 用法。help 不讀設定。
3. 呼叫 [guard_recursion](../../src/drydock_agents/core/settings.py)。指定 backend 時直接選 registry 內的一家。省略時呼叫 `load_enabled_backends(CLEANERS, override=os.environ.get(BACKENDS_ENV))`，其中 `BACKENDS_ENV` 為 `DRY_WORKER_BACKENDS`。None 或空清單提示指定 backend。不從目錄、PATH 或派工模型設定推測。清理不寫入選擇。
4. 依選取順序取得各家的計畫。掃描完即關閉 fd、原生程序和暫存工作目錄。CLI 的 `show_preview(summary)` 只收到公開摘要，包含截止時間、各家組數、估計量、保留及異常原因。警告無法續接、Claude 的本機 MCP 資料可能被移除、避免另一個原生程序同時操作。不顯示未經處理的路徑與原生字串。
5. 有候選、非 dry-run 且 stdin 與提示所在的終端均可互動時，呼叫 `confirm()` 一次。以 stderr 顯示提示與必要摘要，空白或 n 拒絕，僅 y 或 yes 同意，其他輸入重新提示。EOF 與無終端回報不可確認。管線送入 yes 無效。用能區分 EOF 與 KeyboardInterrupt 的讀取方式，避免 Typer 將兩者都轉為 Abort。

## 執行與結果狀態

```text
scan selected profiles → show_preview
  ├─ dry-run / empty / declined / no terminal → finish
  └─ confirmed → for each nonempty original plan
       open and verify profile → try exclusive lock → verify again
       for each original group
         refresh evidence → compare → skip or delete → record outcome
       close adapter processes → unlock → close profile
     → finish
```

執行階段只能遍歷原計畫。需要重查完整列表時以原 root 查找，禁止將新計畫直接交回 execute。root 已消失、成員增減、邊關係或時間改變、進入忙碌狀態、超出原截止時間均跳過。重新掃描不能擴大確認範圍。以 `(backend, root)` 去重結果，逐組記錄。若產生器提早退出，以 `contextlib.aclosing` 或等價的 finally 確保它在鎖內關閉。

| 情況 | 行為 |
| --- | --- |
| 正常預覽、正常保留、無候選、明確拒絕、全部成功 | 退出 0。未知大小顯示未知，混合合計標示已知部分，零筆與無法掃描分開。 |
| 任何 backend 不可用、掃描不完整、無法確認、鎖忙碌、重驗不符、部分失敗 | 退出 1。其他 backend 繼續。使用者拒絕不抹掉已發生的掃描錯誤。 |
| 回應中斷或原生結果矛盾 | 在鎖內進行一次唯讀重查。無法判定則記 unknown，停止該家，不重送刪除。 |
| 用法錯誤 | 退出 2。沿用既有 CLI 診斷。執行期錯誤不得經一律回傳 2 的 `_report_failure()`。 |
| Ctrl+C | 停止新操作，先清理程序及鎖，輸出已完成與未明的部分，退出 130。優先於既有失敗。 |

摘要只累加可確認的原生回報。Claude 的檔案長度是邏輯大小，Codex 無可靠數字時保持未知。agy 的格式化大小保留近似性，按二進位單位換算，不同時加總主列的整樹總數和子列。無磁碟差值推算、持久化計畫或自動重試。

## Profile 與派工互斥

[profiles.py](../../src/drydock_agents/core/profiles.py) 以 `account_home()` 讀取 OS 帳號目錄。抽取接受 backend 與 create 的共用路徑函式，清理固定 create=False。保留原來 `select_profile()` 對 TaskResult 的診斷與 MCP 建立行為。從已驗證的 profile_root 逐層以 `O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC` 開啟，核對 UID、私有權限、`lstat` 與 `fstat` 的 device/inode。取鎖後重比目前路徑與原計畫，目錄被替換時不沿用舊 fd 操作新路徑。

| 呼叫者 | 取得及釋放順序 |
| --- | --- |
| CLI、MCP 的 `Runner._perform()` | 在 `select_profile()` 後、`discovery.version()` 前，以現有 `AsyncExitStack.enter_async_context()` 註冊共享鎖。鎖衝突時用 `LOCK_SH | LOCK_NB` 加短暫可取消的 async sleep 重試，受現有 `asyncio.timeout_at(deadline)` 約束。 |
| 清理掃描、預覽及確認 | 不持獨占鎖。掃描不完整只回報可驗證的範圍，正式執行重新取得描述符。 |
| 已確認的清理 | 每次對一家 profile 目錄 fd 嘗試一次 `LOCK_EX | LOCK_NB`。忙碌則跳過該家。其他鎖錯誤回報失敗，不能當作成功。 |

在 Runner 先註冊共享鎖，再註冊既有 browser 回收回呼及 BrowserRound。堆疊反向退出使通道關閉、worker 回收都早於解鎖。一般派工依賴 [run_process](../../src/drydock_agents/core/execution.py) 的取消與程序群組回收。鎖不跨 exec 繼承，任何例外都要關閉 fd。此協定無法約束外部原生 CLI 或舊版 Drydock。最後一次重驗與檔案移除或原生請求間仍存在競爭窗口。

## 原生程序共用規則

由 `profile_command()` 抽出接受 `Command, backend, profile_path` 的純環境套用函式，保留既有派工包裝。使用固定 argv、每階段獨立的私有暫存 cwd，不傳使用者 prompt，不開 shell，不載入呼叫 repo 設定。核對重驗時的 executable 與 profile 位置。Codex 清除外部 CODEX_SQLITE_HOME 並套用專用 CODEX_HOME，agy 套用專用 HOME 並清除既有 AGY_HOME_NAMES 等覆寫。

啟動前檢查已知儲存路徑及設定。Codex 用 tomllib 解析專用 config.toml 影響 sqlite_home、log_dir 的設定，拒絕未能判定位置的覆寫、外部路徑與連結。agy 檢查專用 HOME 下的原生資料根與對話儲存位置。不可證明隔離時停止該家，不能退回日常 profile。原生列表可能維護自身索引，dry-run 保證不發出刪除操作，不保證原生工具零寫入。

統一用 `asyncio.timeout()` 包住 `run_process()`，建議每次列表或單組操作先採 30 秒，可替換測試值。Codex 多頁 RPC 另檢查 cursor 前進與每個請求期限。原生命令關閉 stdin、回收程序後才釋放鎖。標準錯誤和原始 JSON 只在 adapter 內解讀，映射到固定原因。無法解析的輸出不得當成空清單。

## Claude Code 檔案清單

1. 以 profile fd 開啟 `projects`。只在每個專案的直屬項目找標準 UUID 加 `.jsonl` 的普通檔案。先按 UUID 建立索引，再篩選時間。重複 UUID 跳過所有副本。若無法列完專案而無法證明唯一性，停止該家。既有空 profile 可回報零筆。無主檔的孤立資料與舊備份不納入。
2. 以主檔所在的 project fd 直接開啟同 UUID 目錄，只依名稱開啟 `subagents`、`tool-results`、`mcp-tasks`。只在這三個子樹內遞迴走訪。不存在的可選子目錄視為空，不列舉 UUID 目錄。無論 MCP 任務是否完成，只看檔案時間，不查遠端、不送取消。第一版缺少獨占證據，保留全部 `file-history`，不參與時間或容量計算，預覽明示。依據見[快照實驗](VALIDATION.md#claude-code-快照)。
3. evidence 使用排序後的路徑元件 tuple 與檔案指紋 `(st_dev, st_ino, st_size, st_mtime_ns)`。目錄只比對身分和白名單內的成員，不比較 UUID 目錄 mtime。UUID 目錄原本不存在、之後僅多出白名單外項目時，仍視為同一份空關聯清單，不移除新目錄。檔案只接受帳號擁有的普通檔，拒絕連結、跨裝置、特殊檔案及讀取不完整的組。取所有入選檔案 mtime 最大值及大小總和。主檔和關聯檔案都不讀內容。
4. 取得鎖後重建主檔索引，逐組重查白名單，先完整比對再開始刪除。每次以 `dir_fd`、`follow_symlinks=False` 重驗單一目標，透過 `os.unlink(name, dir_fd=...)` 移除。先檔案後空目錄，由深至淺。白名單內目錄突然非空視為變動，停止該組。僅在嘗試移除 UUID 目錄時容許 ENOTEMPTY，保留外部項目並繼續。最後才移除主檔。不得使用 `rmtree`。
5. 每次實際移除後更新組內進度。在檔案批次之間讓出事件迴圈。首次移除前變動為 skipped，已移除部分檔案後出錯為 failed，保留主檔供下次發現。取消時不能留下仍可繼續刪檔的背景執行緒。

## Codex 本機 App Server

採 [Command.exchange_input](../../src/drydock_agents/core/adapter.py) 搭配 `run_process()`。每次交換由 callback 管理 stdin 與 stdout，既有 execution 層負責讀 stderr、關閉 stdin 和回收子程序。以 `codex app-server` 的本機 stdio 模式啟動，先 initialize 並等待同 ID 回覆，再送 initialized。請求 ID 單調遞增，一次只等一個回覆。逐塊讀取並按換行切割 JSON，限制單一訊框長度，避免整頁超過 StreamReader 預設行長。通知不作為請求回覆，記錄 thread/deleted 的 ID。未知互動請求、RPC 錯誤、截斷或重複 cursor 要中止該輪，不能核准部分分頁。

| 階段 | 操作與不變條件 |
| --- | --- |
| 列表 | `thread/list` 設 `modelProviders=[]`、`sourceKinds=["exec","subAgent"]`，對 archived=false、true 各自從空 cursor 走到 nextCursor 為空。使用已驗證的來源集合，測試兼容 `subAgentThreadSpawn`。不可按年齡提早停頁。 |
| 建樹 | 以 id 索引，對相同 ID 的矛盾版本回報變動。父 ID 取 `parentThreadId` 及 `source.subAgent.thread_spawn.parent_thread_id` 的非空一致值。不能以 sessionId、forkedFromId 推斷。從 exec 根迭代走訪後代，偵測循環、缺邊和跨根重疊。若影響範圍不明，整家不可執行。 |
| 證據 | 每個節點記錄 id、parent、來源、archived、updatedAt、status。按 ID 排序。排除活躍、暫時性與狀態不明的資料。依秒級上界取整組最大值。一般與封存子孫一併納入。 |
| 執行 | 鎖內重新完整列舉，比對原核准組。每組送一次 `thread/delete`，params 只帶根 threadId。不可向每個後代再送刪除。原生請求前保留正在處理的 root，方便中斷時標明結果。 |
| 核對 | 比對成功回覆、收到的通知與重列後的成員。通知可能晚於回覆，不能因缺少同步通知直接重送。部分仍在則回報 failed，出現未核准的通知或重查仍不確定時停止該家。無法確認刪除前後的儲存位置或版本能力時不使用直接刪檔替代。 |

掃描和確認之間不保持 server。執行階段可在同一交換中逐組重驗、刪除、核對，以 adapter 內的結果緩衝保存已完成進度。若交換失聯，待回收後另開一次唯讀交換重查。第一版優先完整性，可接受每組重新列舉的成本。以[跨頁及封存實驗](VALIDATION.md#codex-分頁與連帶刪除)做回歸。

## agy 原生列表與清理

執行環境固定 `TZ=UTC`、`NO_COLOR=1` 和穩定 locale。以[原生驗證](VALIDATION.md#agy-指定主-id-的連帶刪除)的輸出作為格式測試。下列選項都在 ID 前。僅使用完整 UUID。

| 次序 | argv（省略 agy conversations） | 用途 |
| --- | --- | --- |
| 1 | `clean --older-than <Nd> --dry-run` | 取得規則篩選後的 main、子樹、總量。 |
| 2 | `list --limit 0` | 以完整 ID 關聯分鐘級修改時間及 idle 狀態。 |
| 3 | 確認後重做 1、2，再執行 `clean --dry-run <root>` | 規則仍選中、每個成員仍早於原始截止點、ID 預覽與原組完全一致才可執行。 |
| 4 | `clean --yes <root>` | 一次處理一棵樹，禁止與天數混用。 |
| 5 | `list --limit 0` | 比對原生刪除數與核准的所有 ID 是否消失。 |

解析器分別處理空清單、單層及樹狀表頭。依固定欄位與樹狀縮排辨識 root 和 parent，驗證角色、完整 ID、唯一性、表頭筆數與列數。只解析標題前的欄位，禁止從標題擷取 UUID、角色或大小。遇到不完整的樹、未知輸出、無法驗證時區或缺少成員時回報原因。列表中若只知 12:34，取 12:35 的前一奈秒作上界。確認後即使原生天數預覽多出新候選，也只重驗原 root。日期、分鐘、角色、狀態、父子邊和可比大小組成 evidence，不能保證觀察到同一分鐘內大小與狀態都未改變的外部寫入。

## 任務依賴

| 任務 | 依賴 | 主要交付 |
| --- | --- | --- |
| [001 清理契約與協調器](TASK-001-core.md) | 無 | 時間、選取、兩階段計畫與結果 |
| [002 Profile 與派工鎖](TASK-002-profile-lock.md) | 001 | 共用環境、profile 身分、Runner 共享鎖與清理獨占鎖 |
| [003 Claude 檔案清理](TASK-003-claude.md) | 001、002 | 主檔索引、白名單、局部失敗 |
| [004 Codex 分頁與對話樹](TASK-004-codex-list.md) | 001、002 | stdio 協定、全量列表與證據 |
| [005 Codex 刪除與核對](TASK-005-codex-delete.md) | 004 | 根 ID 刪除、通知與失聯重查 |
| [006 agy 清理](TASK-006-agy.md) | 001、002 | 表格解析、ID 重驗及指定根清理 |
| [007 CLI 與註冊](TASK-007-cli.md) | 003、005、006 | 兩層 help、確認與摘要、三家接線 |
| [008 整合驗收與文件](TASK-008-acceptance.md) | 007 | 跨程序、隔離原生驗收、操作手冊 |

001、002 完成後，003、004 和 006 可分別進行。005 使用 004 的查詢結果。三家都通過 adapter 測試後再公開 CLI。每份任務前言的 depends_on 只列直接依賴。

## 驗收追蹤

沿用 [tests/conftest.py](../../tests/conftest.py) 的 account_profiles、fixture_env 及 worker_cli。子程序經 [cli_entry.py](../../tests/fixtures/cli_entry.py) 覆寫帳號目錄，不能只設定 HOME。worker_cli 以管線輸入，正向確認另用 PTY。原生驗收另建隔離 profile 和合成對話，與預設離線測試分開。對應結果見[整合驗收](ACCEPTANCE.md)。

| [需求編號](README.md#驗收條件) | 主責任務 | 驗證重點 |
| --- | --- | --- |
| 1 | 001、003–006 | 固定時間、精度上界、跨樹保留與重驗 |
| 2 | 002–006 | 專用目錄、連結、原生環境與外部資料不變 |
| 3 | 001、005–007 | 部分成功、未知大小、錯誤隔離及輸出保密 |
| 4 | 002、007、008 | 取消、重跑、續接、CLI 與 MCP 不觸發清理 |
| 5 | 001、007 | help、缺值、錯誤格式及無副作用 |
| 6、7 | 002、003、008 | 持鎖、檔案替換、重複 UUID、快照與部分進度 |
| 8、9 | 003、008 | MCP 僅看時間、忽略白名單以外的變更 |
