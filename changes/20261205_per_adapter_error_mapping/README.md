# Refactor：原生錯誤對應改由各 adapter 的 error handler 負責

- 狀態：已實作（2026-12-07），TASK-001～005 皆已完成
- 分支：`refactor/per-adapter-error-mapping`（從 `main` 的 `ee16bf0` 建立）
- 分工：Codex agent（herdr 的 development pane）依 TASK 實作；Claude 負責 code review。
- 流程：一次一個 TASK，依編號進行。實作者完成一個 TASK 後不要 commit，回報變更檔案與測試結果；review 通過後由 Claude commit，一個 TASK 一個 commit，再指派下一個 TASK。

## 文件

| 文件 | 內容 | 給誰看 |
| --- | --- | --- |
| README.md（本文件） | 問題、目標、範圍、對外行為變更、驗收條件 | 所有人 |
| [INVENTORY.md](INVENTORY.md) | 登入失敗各說法的來源盤點與證據 | review、日後查證 |
| [SYSTEM_DESIGN.md](SYSTEM_DESIGN.md) | 名詞、模組責任、設計模式、新增訊息的流程 | 實作前先讀 |
| [LLD.md](LLD.md) | 確切的模組、函式、規則表、呼叫位置與測試 | 實作依據 |
| `TASK-00x-*.md` | 依序執行的工作項目與各自的驗收條件 | 實作者 |
| `evidence/`（已於 2026-12-08 移除） | 三個 harness 登入失敗的真實輸出。專案公開後不在 `changes/` 保留擷取的輸出；相同的檔案在 `tests/fixtures/native/` | 測試資料來源 |

文件之間如有不一致，以 LLD.md 為準，並回報給 review 修正文件。

## 問題

各 harness 回報錯誤的格式與措辭都不同。Drydock 對 main agent 的回覆（錯誤碼、訊息、remedy）由 core 統一定義，但「某段原生輸出代表哪個錯誤碼」目前有兩個問題：

1. **跨 harness 共用的比對。** `core/errors.py` 的 `native_auth_failure` 把三家的登入失敗說法混在同一個 regex，三個 adapter 都拿它判斷。某家的說法可能讓另一家誤判，改一家也會影響另外兩家。盤點發現其中 7 組說法沒有任何 harness 會輸出，也漏了 5 個實際會輸出的說法（見 [INVENTORY.md](INVENTORY.md)）。
2. **對應規則混在解析程式裡。** Claude 與 Codex 的對應寫在 `output.py` 的 `if/elif` 串中，agy 的寫在 `diagnostics.py`。發現新的原生錯誤訊息時，要在解析輸出的程式裡改判斷邏輯。

## 目標

1. 每個 adapter 有自己的 `error_handler.py`，用一張**有序規則表**把原生錯誤對到 Drydock 錯誤碼。新增原生訊息只需加一條規則，不必改 `output.py`。
2. 規則機制（規則型別、條件組合、依序比對）放在 core，不含任何 harness 的說法；規則內容放在各 adapter。
3. 每條規則註明來源（harness 版本與輸出）；尚未查證的舊規則明確標為 unverified。
4. 登入失敗的規則依盤點結果改寫，並以真實輸出作為測試資料。

## 範圍

**本次做：**

- 新增 `core/error_rules.py`（規則機制）。
- 新增 `adapters/claude/error_handler.py`、`adapters/codex/error_handler.py`；`adapters/agy/diagnostics.py` 改名為 `adapters/agy/error_handler.py`。
- 三家現有的錯誤對應（登入、session、model、effort、sandbox、連線、設定、啟動）全部轉成規則表。登入以外的規則**照搬**，行為不變。
- 刪除 `core/errors.py` 的 `native_auth_failure`。
- 以 `evidence/` 建立測試資料與測試；修改一個不是真實 Claude 輸出的測試 fixture（見 LLD §9）。
- 更新 `docs/System-Design.md` 的模組說明。

**本次不做：**

- 不改錯誤碼、訊息、remedy（`_MESSAGES`）、`Diagnostic` 欄位、Runner 的 profile 診斷與 `category`。
- 不改警告（工具被拒、sandbox 錯誤、web 搜尋等）的產生方式，它們留在 `output.py`。
- 不為 unverified 規則補查證，也不把 Claude 的 `api_error` 用在登入以外的錯誤碼。另開變更處理。

## 對外行為變更

只有登入失敗（`authentication_failed`，經 Runner 轉為 `worker_profile_authentication_failed`）的判斷有變。以下是完整清單，其餘輸入的分類結果都必須與 `main` 相同。

| # | adapter | 輸入 | `main` 的結果 | 變更後 |
| --- | --- | --- | --- | --- |
| 1 | Claude | JSON result 的 `api_error` 為 `no_credential` 或 `authentication_failed`，或 `api_error_status` 為 `401`，或錯誤紀錄（`errors[]` 中的物件，或 `error` 物件）的 `status` 為 `401`；不論錯誤文字為何 | 只看文字：stderr 有無關內容時為 `worker_failed` | `authentication_failed` |
| 2 | Claude | 文字含 `failed to authenticate` | 只有同時含 `API Error: 401` 時才是登入失敗 | `authentication_failed` |
| 3 | Codex | 文字含 `not signed in`、`codex login` 或 `no codex credentials were found` | `worker_failed` | `authentication_failed` |
| 4 | agy | 文字含 `authentication failed`（例如 result 的 `error: "authentication failed or timed out"`，且沒有 stderr） | `worker_failed` | `authentication_failed` |
| 5 | 三家 | 文字只含下列說法：`please log in`、`login required`、整行只有 `unauthorized` 或 `unauthenticated`、`http 401`／`http status 401`、`status 401`／`status: 401`／`status_code 401`、`code 401`／`code: 401`、`invalid api key`／`invalid_api_key` | `authentication_failed` | 依其他規則判斷，通常為 `worker_failed`（原文在 `detail`） |
| 6 | Claude | 文字只含其他家的說法：`401 unauthorized`、`not authenticated`、`authentication required` | `authentication_failed` | 同 #5 |
| 7 | Codex | 文字只含其他家的說法：`api error: 401`、`authentication_error`、`please run /login`、`not logged in`、`not authenticated`、`authentication required` | `authentication_failed` | 同 #5 |
| 8 | agy | 文字只含其他家的說法：`api error: 401`、`401 unauthorized`、`authentication_error`、`please run /login`、`not logged in` | `authentication_failed` | 同 #5 |

說明：

- #1 中錯誤紀錄（`errors[]` 或 `error`）的 `{status: 401}` 原本經 `native_error_text` 轉成文字 `status: 401` 再被 regex 命中；變更後改由結構化欄位判斷，結果相同（既有整合測試 `test_worker_io.py::test_claude_diagnostic_credential_continuations_at_public_entries` 的 `error_record` 與 `both` 案例涵蓋）。
- #5～#8 的說法都沒有任何證據顯示該 harness 會輸出（見 [INVENTORY.md](INVENTORY.md)）。
- 其中 `HTTP 401 Unauthorized` 這類同時含 `401 Unauthorized` 的文字，對 Codex 仍是 `authentication_failed`。

## 驗收條件

- [x] `core/errors.py` 沒有 `native_auth_failure`；`src/` 中沒有任何地方引用它。
- [x] `core/error_rules.py` 不含任何 harness 的說法或欄位值。
- [x] 三家都有 `error_handler.py`，各自匯出 `RULES` 與 `native_error(native: NativeError, task: TaskResult) -> Diagnostic`；`output.py` 不再含錯誤碼判斷。
- [x] 每條規則的 `source` 都不是空字串；所有登入失敗規則的 `source` 都不是 unverified。
- [x] 上表 #1～#8 都有單元測試；`evidence/` 的三份真實輸出都分類為 `authentication_failed`。
- [x] 除 LLD §9 指定的 fixture 修改外，既有測試不修改即全部通過（`uv run pytest tests`）。
- [x] `uv run pre-commit run --files <變更的檔案>` 通過。
