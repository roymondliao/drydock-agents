# 盤點：登入失敗說法的來源

日期：2026-12-05。本文件只記錄證據與結論；規則的確切寫法見 [LLD.md](LLD.md)。

## 方法

1. **真實輸出。** 以空的設定目錄執行三個 harness，取得「沒有登入」時的實際輸出，存放在 `evidence/`。過程不使用任何帳號或憑證。`evidence/` 已於 2026-12-08 移除，相同的檔案在 `tests/fixtures/native/`。
2. **執行檔字串。** 在三個原生執行檔中搜尋使用者看得到的訊息，確認每個說法屬於哪一家。只把使用者訊息當作證據；HTTP 函式庫、設定檢查等內部字串不算。
3. **git 歷史。** `native_auth_failure` 是在 `8c35219` 把三個 adapter 原本各自的清單合併而成。

## 真實輸出（`evidence/`）

| 案例 | harness 版本 | 指令 | 退出碼 |
| --- | --- | --- | --- |
| `evidence/claude/not-logged-in.*` | Claude Code 2.1.337 | `echo "say hi" \| CLAUDE_CONFIG_DIR=<空目錄> HOME=<空目錄> claude -p --output-format json` | 1 |
| `evidence/codex/not-logged-in.*` | Codex CLI 0.174.0 | `CODEX_HOME=<空目錄> HOME=<空目錄> codex exec --json --skip-git-repo-check "say hi" < /dev/null` | 1 |
| `evidence/agy/not-logged-in.*` | agy 1.5.25 | `echo '{"event":"user","message":{"content":"say hi"}}' \| HOME=<空目錄> agy --input-format stream-json --output-format stream-json` | 1 |

檔案內容不含帳號、使用者路徑或憑證：Claude 只有隨機的 session ID；Codex 的 `cf-ray` 與 request ID 是未登入請求的追蹤碼。

各輸出的重點：

| harness | 結構化訊號 | 文字 |
| --- | --- | --- |
| Claude | stdout 的 JSON result：`"is_error": true`、`"api_error": "no_credential"`、`"api_error_status": null`、`"terminal_reason": "api_error"` | `"result": "Not logged in · Please run /login"`；stderr 為空 |
| Codex | 只有事件類型 `turn.failed`，沒有錯誤分類欄位 | `unexpected status 401 Unauthorized: Missing bearer or basic authentication in header, ...`（`error` 事件重複多次，最後一則在 `turn.failed`） |
| agy | stdout 的 result：`"status": "ERROR"`、`"error": "authentication failed or timed out"` | stderr：`Error: authentication required. Run 'agy' to log in, then retry.` 與 `error: authentication failed or timed out` |

Claude 的 `api_error` 是一組列舉值。執行檔中可見的值：`no_credential`、`authentication_failed`、`model_not_found`、`rate_limit`、`overloaded`、`server_error`、`billing_error`、`invalid_request`、`cloud_credential_error`、`oauth_org_not_allowed`、`account_on_hold`、`verification_required`、`max_output_tokens`、`unknown`。本次只用前兩個。

另一個發現：Claude 經 stdin 傳入 prompt 但 stdin 等待逾時時，stderr 會出現 `Warning: no stdin data received in 3s, ...`。`main` 組錯誤訊息時 stderr 排在 `result` 之前，因此這種情況下登入失敗會被判成 `worker_failed`。改用 `api_error` 判斷可以避免（README 行為變更 #1）。

## `native_auth_failure` 各說法的歸屬

| 說法 | 屬於 | 證據 | 結論 |
| --- | --- | --- | --- |
| `API Error: 401` | Claude | 執行檔：`API Error: 401 Invalid API key · Please run /login` | 保留於 Claude |
| `authentication_error` | Claude | 執行檔：Anthropic API 錯誤本文 `{"type":"error","error":{"type":"authentication_error",...}}` | 保留於 Claude |
| `not logged in`、`please run /login` | Claude | 真實輸出 | 保留於 Claude |
| `status: 401` 等文字 | Claude（結構化） | 錯誤紀錄（`errors[]` 的項目或 `error` 物件）的 `{status: 401}` 經 `native_error_text` 轉成的文字 | 改用結構化欄位 `error_statuses` |
| `401 unauthorized` | Codex | 真實輸出：`unexpected status 401 Unauthorized` | 保留於 Codex |
| `authentication required` | agy | 真實輸出（stderr） | 保留於 agy |
| `not authenticated` | agy | 執行檔：`Error: shared CLI server is not authenticated (%v). Run '%s' to sign in first.` | 保留於 agy |
| `invalid api key`、`invalid_api_key` | 無 | Codex 執行檔中的 `Invalid API key environment variable name.` 是設定檢查訊息；Claude 的使用者訊息是 `API Error: 401 Invalid API key`，已被 `API Error: 401` 涵蓋；`invalid_api_key` 只是 Claude 內部分類名 | 刪除 |
| `please log in` | 無 | 三家都沒有這句使用者訊息 | 刪除 |
| `login required` | 無 | 只見於 Codex 內部字串 `ChatGPT OAuth login required for SSH`，與 exec 登入失敗無關 | 刪除 |
| 整行 `unauthorized`、`unauthenticated` | 無 | 三家都不會只輸出這一個字 | 刪除 |
| `http 401`、`http status 401` | 無 | 三家的使用者訊息都不是這種格式 | 刪除 |
| `code 401`、`code: 401`、`status_code 401` | 無 | 同上 | 刪除 |

## 遺漏、應補上的說法

| 說法 | 屬於 | 證據 |
| --- | --- | --- |
| `failed to authenticate` | Claude | 執行檔：`Failed to authenticate. API Error: 401 ...`；合併前 Claude 清單有，合併後遺漏 |
| `not signed in` | Codex | 執行檔：`Not signed in. Please run 'codex login' to sign in with ChatGPT` |
| `codex login` | Codex | 同上，以及 `Run codex login or provide an API key through a supported auth env var.`；合併前 Codex 清單有，合併後遺漏 |
| `no codex credentials were found` | Codex | 執行檔：`no Codex credentials were found` |
| `authentication failed` | agy | 真實輸出：result `error: "authentication failed or timed out"` |

Codex 執行檔中也有 `Not logged in`，但它是 `codex login status` 的狀態標籤（`Auth: ... Not logged in`），不是 `codex exec` 的錯誤訊息，因此不列入 Codex 規則。
