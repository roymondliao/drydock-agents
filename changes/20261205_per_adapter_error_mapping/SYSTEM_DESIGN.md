# 系統設計：原生錯誤對應

狀態：設計完成，待實作（2026-12-06）。確切的程式介面與規則見 [LLD.md](LLD.md)。

## 名詞

| 名詞 | 意思 |
| --- | --- |
| 原生錯誤 | harness 在一輪失敗時輸出的錯誤內容：文字（錯誤訊息、stderr）與結構化欄位（例如 Claude 的 `api_error`） |
| 錯誤碼 | Drydock 對 main agent 的統一分類，例如 `authentication_failed`，定義在 `core/errors.py` 的 `_MESSAGES` |
| `NativeError` | `output.py` 從原生輸出取出、交給 error handler 的原生錯誤（`text`、`fields`、`resume`） |
| 規則（`ErrorRule`） | 一個條件加上它代表的錯誤碼、欄位、layer 與來源 |
| 規則表（`RULES`） | 一個 adapter 的有序規則清單 |
| error handler | 各 adapter 的 `error_handler.py`：持有規則表，提供 `native_error()` 入口 |
| 來源（`source`） | 規則的證據：harness 版本與輸出；尚未查證的寫 `UNVERIFIED` |

## 執行流程

```text
原生 harness ──stdout / stderr / exit code──▶ adapters/<backend>/output.py
                                                │ 解析回覆、session、使用量、警告
                                                │ 失敗時：取出 NativeError(text, fields, resume)
                                                ▼
                                           adapters/<backend>/error_handler.py
                                                │ native_error(native, task)
                                                │   = classify(RULES, native, task)
                                                ▼
                                           core/error_rules.py classify()
                                                │ 依序檢查規則，第一條成立的決定錯誤碼；
                                                │ 都不成立 → worker_failed
                                                ▼
                                           core/errors.py diagnostic()
                                                │ 錯誤碼 → 訊息、remedy、Diagnostic
                                                ▼
                                           Runner ──▶ TaskResult ──CLI / MCP──▶ main agent
                                                （profile 診斷、category、遮蔽憑證：不變）
```

agy 另有一條路徑：派工前的權限查詢（`adapters/agy/workspace_access.py`）也用 agy 的 error handler 判斷登入失敗與啟動失敗。

## 模組責任

| 模組 | 負責 | 不負責 |
| --- | --- | --- |
| `core/errors.py` | 錯誤碼、訊息、remedy、`diagnostic()`、`Diagnostic`；警告建構函式；`native_error_text`；遮蔽憑證 | 判斷原生輸出代表哪個錯誤碼 |
| `core/error_rules.py`（新增） | `NativeError`、`ErrorRule`、條件函式、`classify()`、`matches()`、`UNVERIFIED` | 任何 harness 的說法、欄位名稱或欄位值 |
| `adapters/<backend>/output.py` | 解析原生輸出；決定這一輪是否失敗；失敗時組出 `NativeError`；產生警告 | 決定錯誤碼 |
| `adapters/<backend>/error_handler.py`（新增；agy 由 `diagnostics.py` 改名） | 這家的 `RULES`；`native_error()`；agy 另有 `failure_detail()`、`auth_failure()` | 解析輸出格式 |

「是否失敗」與「是哪種失敗」分開：`output.py` 依退出碼、終態事件、`is_error` 等判斷這一輪失敗了，error handler 只回答是哪種失敗。

## 設計模式

**有序規則表（Chain of Responsibility 的資料化寫法）＋可組合的條件（Specification）。**

- 規則表是一串 `ErrorRule`。`classify()` 由上而下檢查，第一條條件成立的規則決定錯誤碼。順序就是優先序，照搬 `main` 中 `if/elif` 的順序。
- 條件是 `NativeError -> bool` 的函式，由小函式組合：`contains`（不分大小寫的子字串）、`starts_with`、`pattern`（regex）、`field_in`（結構化欄位）、`all_of`、`any_of`、`resuming`。
- 規則是資料：可以逐條測試，也能用測試檢查每條規則都有來源。

不採用的方案：

| 方案 | 原因 |
| --- | --- |
| 每家一個 handler 類別，內部用 `if/elif`（Strategy） | adapter 本身已是依 backend 選用的 strategy；再包一層類別，新增訊息仍要改判斷邏輯 |
| 規則寫在 TOML／YAML | 來源註明與條件組合（例如「只在續接時」）要另寫設定語法，也失去型別檢查 |

## 新增原生錯誤訊息的流程

1. 取得真實輸出，存入 `tests/fixtures/native/<backend>/`，並在 `tests/fixtures/native/README.md` 記錄版本、指令與退出碼。
2. 在該家的 `error_handler.py` 新增或擴充規則，`source` 寫明 harness 版本與輸出。
3. 以該測試資料寫單元測試。

`output.py` 不需修改。只有 harness 把錯誤放到新的輸出位置（例如新的 JSON 欄位）時，才改 `output.py` 的取出邏輯，這屬於解析格式的變更。

## 判斷原則

1. **結構化欄位優先。** 例如 Claude 的 `api_error`。結構化規則排在文字規則之前。
2. **只比對該 harness 實際會輸出的說法。** 新規則必須有來源與真實輸出的測試資料。
3. **都不成立就回 `worker_failed`。** 原生文字完整放在 `detail`，由 main agent 判讀。不為了「可能出現」的說法預先加規則。

## 設計決策

- **`output.py` 的職責縮小為解析。** [adapter 重構設計](../20261203_adapter_refactor/SYSTEM_DESIGN.md)原本讓 `output.py` 負責「結果、使用量、session 與原生診斷」。本變更把錯誤碼的判斷移到 error handler；警告仍由 `output.py` 產生。`docs/System-Design.md` 同步修改；`changes/20261203_adapter_refactor/` 是歷史紀錄，不修改。
- **機制在 core，內容在 adapter。** `core/error_rules.py` 不含任何 harness 的說法，維持「core 不判斷原生輸出意思」。
- **登入以外的規則照搬。** 說法、順序、`field`、`layer` 與 `main` 完全相同，`source` 為 `UNVERIFIED`。
- **登入規則依盤點改寫。** 見 [INVENTORY.md](INVENTORY.md) 與 README 的行為變更表。

## 範圍外

- 為 `UNVERIFIED` 規則取得真實輸出並補來源。
- 用 Claude 的 `api_error` 判斷登入以外的錯誤碼（例如 `model_not_found`）。
- 警告的文字比對（例如 agy ERROR step 的 `permission check failed`）是否也改用規則表。
