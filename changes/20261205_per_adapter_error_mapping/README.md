# Refactor：原生錯誤對應改由各 adapter 負責

狀態：提案（2026-12-05），排在 `fix/agy-worker-round-issues` 完成之後處理

## 問題

各 harness 回報錯誤的格式與措辭都不同。Drydock 對 main agent 的回覆應該統一，但「原生輸出要對到哪個錯誤碼」應該由各 adapter 決定。

目前大部分已經這樣分工，例外是 `native_auth_failure`（[errors.py](../../src/drydock_agents/core/errors.py#L367)）：它把各家的說法混在同一個 regex 裡（例如 `please run /login` 是 Claude 的訊息，`401 unauthorized` 是通用的 HTTP 訊息），三個 adapter 都拿它來比對。

這有兩個風險：

- **誤判。** 某一家的說法可能出現在另一家的一般輸出裡。BUG-002 就是同一類問題：以關鍵字比對工具輸出，指錯了步驟（見 [BUG-002](../20261205_fix_agy_worker_round_issues/BUG-002-permission-warning-points-to-wrong-step.md)）。
- **改一家會影響全部。** 某個 harness 改了措辭，就要改共用的 regex，連帶影響另外兩家。

## 現況

| 位置 | 內容 | 性質 |
| --- | --- | --- |
| core：`_MESSAGES`、`diagnostic()` | 統一的錯誤碼、訊息、remedy | 統一回覆（保留） |
| core：`Diagnostic`、`tool_denied_warning`、`sandbox_failure_warning` | 回覆格式與建構 | 統一回覆（保留） |
| core：`native_error_text` | 讀取 `{code, type, message}` 結構 | 結構讀取，不是文字比對（保留） |
| core：`redact_native_detail` 等 | 遮蔽憑證 | 安全措施，所有輸出都要經過（保留） |
| core：`native_auth_failure` | 三家共用的登入失敗 regex | **要拆** |
| Claude：[`_native_error`](../../src/drydock_agents/adapters/claude/output.py#L19) | 字串清單對到錯誤碼，並呼叫 `native_auth_failure` | adapter 各自負責 |
| Codex：[`_native_error`](../../src/drydock_agents/adapters/codex/output.py#L15) | 同上 | adapter 各自負責 |
| agy：[`native_error`](../../src/drydock_agents/adapters/agy/diagnostics.py#L10)、[`workspace_access`](../../src/drydock_agents/adapters/agy/workspace_access.py#L94) | 同上 | adapter 各自負責 |

## 原則

1. **core 只定義統一的回覆**：錯誤碼、訊息、remedy、`Diagnostic` 格式與建構函式。遮蔽憑證是安全措施，留在 core。
2. **對應方式由各 adapter 負責**：
   - 優先使用結構化欄位，例如 agy 的 `denied_actions` 與 ERROR step、Claude 的 `is_error`／`subtype`／`permission_denials`、Codex 的事件類型。
   - 只有原生輸出沒有結構時才比對文字。這類 regex 放在該 adapter 內，註明來自哪個版本的哪種輸出，並以真實輸出作為測試資料。
3. **各 adapter 只比對自己實際會輸出的說法。**

## 工作項目

1. 盤點 `native_auth_failure` 的每個說法實際來自哪個 harness：查 git 歷史、既有測試資料，必要時實測。
2. 將 `native_auth_failure` 拆成各 adapter 自己的判斷；確認沒有其他 adapter 依賴不屬於自己的說法。
3. 檢查各 adapter `_native_error` 的字串清單：能改用結構化欄位的就改；保留的文字比對補上來源註明與真實輸出的測試。
4. 全部單元測試與整合測試通過；錯誤碼與回覆內容不變。

## 驗收條件

- [ ] core 不再有任何跨 harness 共用的錯誤分類 regex。
- [ ] 每個文字比對都有來源註明，並有以真實輸出建立的單元測試。
- [ ] 對同樣的原生輸出，main agent 收到的錯誤碼、訊息與 remedy 和重構前相同。
