# BUG-002：`tool_permission_denied` 警告指向錯誤的步驟與工具

## 摘要

同一個 round（session `2aa9f9ff-663d-47f1-9f44-01d6f18eb645`，見 [BUG-001](BUG-001-agy-ends-without-answer-after-permission-denial.md)）中，真正被權限拒絕的是 step 58 的 `read_file`。Drydock 的 `warnings` 卻回報：

```json
{
  "code": "tool_permission_denied",
  "message": "agy reported a permission denial for run_command during this run.",
  "detail": "The tool's output was truncated ... steps/52/output.txt ... Duration: 37s\nCommand exited with code 1.\n\nThere were sandbox errors that may or may not be related to the failure. ..."
}
```

- 工具名稱錯：回報 `run_command`，實際被拒的是 `read_file`。
- 步驟錯：`detail` 是 step 52（`pytest` 的輸出，exit code 1），那一步沒有被權限拒絕，只是 agy 附註「There were sandbox errors that may or may not be related」。
- 遺漏：step 58 的 `read_file` 拒絕訊息（`permission check failed for read_file ".../pre-commit.log": user denied permission ...`）沒有出現在任何 warning 或 error。

## 預期行為

- `tool_permission_denied` 只在 transcript 有 `permission check failed` 一類的拒絕時發出，並標示正確的工具名稱與目標路徑。
- 指令因 sandbox 限制失敗（例如 `Operation not permitted`）是另一種情況，最好用不同的 code（例如 `sandbox_error`），`detail` 只節錄相關行，而不是整段測試輸出。

## 重現條件

1. agy 的 `run_command` 執行一個會碰到 sandbox 限制而失敗的指令。本例是 `pytest`，其中有測試呼叫 git（觸發 xcode-select 的 `Operation not permitted`）與 Unix socket。agy 在輸出加上「There were sandbox errors ...」。
2. 之後 `read_file` 讀授權範圍外的路徑，被權限檢查拒絕。
3. 觀察 Drydock 結果的 `warnings`。

## 推測原因（未驗證）

> 2026-12-05 已確認，見[調查結果](#調查結果2026-12-05)。

Warning 偵測可能是比對工具輸出中的「sandbox errors」或「permission」字樣，而不是比對 agy 的權限拒絕事件（step `status: ERROR`、`error` 以 `permission check failed for <tool>` 開頭）。因為 step 52 的輸出先出現這些字樣，所以被當成拒絕事件；step 58 的真正拒絕反而沒被擷取。

## 證據位置

- `~/.drydock-agents/agy/.gemini/antigravity-cli/brain/2aa9f9ff-663d-47f1-9f44-01d6f18eb645/.system_generated/steps/52/output.txt`
- 同目錄 `logs/transcript.jsonl` 的 step 58（`"status":"ERROR"`）

## 調查結果（2026-12-05）

### 與 BUG-001、BUG-003 的關係

| 關聯 | 說明 |
| --- | --- |
| 同一串事件 | 誤抓的 step 52：pytest 輸出中的 `Operation not permitted`（共 8 處）來自 [BUG-003](BUG-003-git-unusable-in-agy-sandbox.md) 的 sandbox 限制（git shim、Unix socket）。漏抓的 step 58，就是 [BUG-001](BUG-001-agy-ends-without-answer-after-permission-denial.md) 被拒的那一步 |
| 同一層修正 | 與 BUG-001 同屬「兜底」層：讓 main agent 知道真正的原因。BUG-001 要讀的 `state: ERROR` 事件，也是正確警告所需的訊號 |
| 同一個檔案 | `src/drydock_agents/adapters/agy/output.py` |

但 BUG-002 有獨立的根源（偵測方式本身），修好 BUG-001、BUG-003 也不會消失：

| 情況 | BUG-002 是否仍在 |
| --- | --- |
| BUG-003 修好，git 可執行 | 本次 git 的誤判消失，但 Unix socket 失敗仍輸出 `Operation not permitted`，仍會誤判為 `run_command` 被拒 |
| BUG-001 修好，讀取 `ERROR` 事件 | step 58 會被正確回報，但 `_tool_warning` 的關鍵字比對仍在，誤判照舊 |

### 原因（已確認）

`_tool_warning`（`output.py:11`）把 `tool_info.error` 與 `tool_info.output` 串在一起，轉小寫並把 `_` 換成空白後，比對 `permission denied`、`operation not permitted`、`denied by` 等關鍵字。

1. **對任意指令輸出做關鍵字比對，必然誤判。** step 52 是 `state: DONE` 的 `run_command`，輸出中的 `Operation not permitted` 命中關鍵字，被回報為 `run_command` 的權限拒絕。任何測試輸出、`grep` 結果或文件內容含這些字，都會誤判。
2. **測試使用的格式不是 agy 的真實輸出，真正的拒絕比對不到。**

| | `error.type` | `error.message` |
| --- | --- | --- |
| 現有測試（`tests/unit/test_agy.py:160`） | `PERMISSION_DENIED` | `Workspace policy rejected it` |
| agy 1.5.24 實際輸出（BUG-001 的重現） | `TOOL_ERROR` | `permission check failed for read_file "<path>": user denied permission for read_file(<path>) ...` |

現有測試會通過，是因為 `PERMISSION_DENIED` 換掉底線後剛好等於 `permission denied`。實際格式不含任何關鍵字（`user denied permission` 不等於 `permission denied`），所以 step 58 沒有產生警告。這個偵測沒有以 agy 的真實輸出驗證過。

## 修正方向

不再比對關鍵字，改看結構化欄位，分成三類：

| 類別 | 判斷依據 | 回報 |
| --- | --- | --- |
| 權限拒絕 | `state: ERROR`，且 `error.message` 以 `permission check failed for <tool>` 開頭 | `tool_permission_denied`，附正確的工具與目標路徑 |
| sandbox 造成的指令失敗 | `run_command` 的輸出帶有 agy 的附註 `There were sandbox errors ...` | 另一個 code（例如 `sandbox_error`），只節錄相關行，讓 main agent 分辨「環境造成的失敗」與「task 本身的失敗」 |
| 其他 | — | 不產生警告 |

- 測試改用 agy 真實輸出的格式。BUG-001 重現取得的 stream 可直接作為權限拒絕的測試資料；sandbox 失敗的真實格式需再取得一次。
- 與 BUG-001 改的是同一個函式、讀的是同一個訊號，程式修正可一起進行；文件維持分開。

## 實作（2026-12-05）

- `src/drydock_agents/adapters/agy/output.py` 不再比對關鍵字：
  - 權限拒絕：`state: ERROR`，且 `error.message` 第一行符合 `permission check failed for <action> "<target>"`。回報 `tool_permission_denied`，`detail` 為 `<action> <target>: <訊息第一行>`。agy 回報的是權限動作（例如 `edit_file` 被拒時是 `write_file`）。
  - sandbox 造成的失敗：工具輸出含 `There were sandbox errors`。回報 `sandbox_error`，`detail` 為指令加上輸出中含 `Operation not permitted` 或 `Permission denied` 的行（最多 5 行）；沒有這類行時取第一行。
  - 其他輸出即使含有權限相關字眼，也不產生警告。
- `src/drydock_agents/core/errors.py`：新增 `sandbox_failure_warning`。
- 測試改用 agy 1.5.25 的真實格式（`tests/unit/test_agy.py`），原本的假格式 `PERMISSION_DENIED` 已移除。`tests/integration/test_agy_workspace_access_native.py` 的 sandbox 寫入失敗改為期待 `sandbox_error`，以真實 agy 執行通過。
