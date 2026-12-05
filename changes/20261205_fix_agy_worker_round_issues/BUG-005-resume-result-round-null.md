# BUG-005：`resume` 的結果 `round` 為 `null`

## 摘要

同一個 agy session（`2aa9f9ff-663d-47f1-9f44-01d6f18eb645`）的三輪結果：

| 輪次 | 呼叫 | 結果 `round` | `status` |
| --- | --- | --- | --- |
| 1 | `start` | `1` | `failed` |
| 2 | `resume` | `null` | `completed` |
| 3 | `resume` | `null` | `completed` |

`start` 有輪次編號，兩次 `resume` 都是 `null`。Host 無法從結果判斷這是同一 session 的第幾輪，也無法用輪次對應 log。

## 預期行為

`resume` 的結果帶遞增的輪次（本例為 2、3）；若 `round` 只對 `start` 有意義，文件（`reference/mcp.md`「Read the result」）應說明 `resume` 時為 `null` 的原因。

## 重現條件

1. 以 agy backend `start` 一輪（成功或失敗都可）。
2. 用結果的 `backend`、`session_id`、`workspace` 呼叫 `resume`。
3. 觀察結果的 `round`。

尚未用 codex backend 驗證是否相同。

## 嚴重度

低：不影響答覆內容，只影響追蹤與除錯。

## 調查結果（2026-12-05）

### `round` 為什麼是 `null`

- `src/drydock_agents/core/runner.py:115` 對 `resume` 固定設 `round=None`，與 backend 無關，Codex、Claude 也一樣。
- Phase 2 設計（`changes/20261126_phase_02_session_continuation/LLD.md:38`）的決定：resume 以 `round: null` 表示「原生對話累計到第幾輪，Drydock 不知道」。
- Drydock 沒有可靠的來源能算出輪次：
  1. **Drydock 不保存 session 狀態。** `resume` 只收到 `backend`、`session_id`、`workspace`，用來找到原本的 session，裡面沒有輪次。
  2. **native harness 也沒有提供。** agy 結果中的 `num_turns` 是同一輪裡模型來回的次數，不是 dispatch 的輪次（只送一輪也會是 2）。
  3. **自己記計數器會記錯。** 同一個 session 可能在 Drydock 以外被續接（例如 user 直接執行 `codex resume <session_id>`），也可能第 1 輪走 MCP、第 2 輪走 CLI，或 MCP server 重啟。這些情況下計數器的數字是錯的，比 `null` 更糟。

### 結論：移除 `round`

`start` 永遠回 `1`，`resume` 永遠回 `null`。host 本來就知道自己呼叫的是哪一個，這個欄位沒有提供任何資訊；名稱又讓人以為它是輪次，本報告就是因此而來。需要輪次的 host 自己計算最可靠，每一輪的結果都會回到 host。

## 修正方向（已確定）

| 項目 | 內容 |
| --- | --- |
| 結果格式 | 移除 `TaskResult.round`（`src/drydock_agents/core/schemas.py:209`）與 `runner.py:115` 的設定。這是不相容的變更，要升版本號；skill 文件沒有提到 `round`，照 skill 使用的 host 不受影響 |
| 程式內部 | `src/drydock_agents/adapters/claude/output.py:30` 以 `task.round is None` 判斷 resume，改成明確的內部旗標（例如由 adapter 傳入是否為 resume），不借用公開欄位 |
| 測試 | `test_resume.py`、`session_acceptance.py`、`codex_worker_acceptance.py`、`test_worker_io_native.py` 移除 `round` 的斷言；`test_host_trace.py`、`host_plugin_acceptance.py` 改用其他方式區分 start 與 resume 的結果 |
| 設計文件 | 在 Phase 2 LLD 加註：`round` 已移除 |

## 實作（2026-12-05）

- 移除 `TaskResult.round` 與 runner 的設定。
- `Adapter.parse` 新增關鍵字參數 `resume`，由 runner 傳入；Claude 以它判斷「找不到 session」是否歸為 `resume_session_unavailable`。新增 `tests/unit/test_claude.py::test_missing_session_is_reported_only_when_resuming`。
- 測試：移除 `round` 的斷言；`host_plugin_acceptance.py` 改為依產生輸出的指令（start 或 resume）區分結果。
- Phase 2 LLD 加註 `round` 已移除。
