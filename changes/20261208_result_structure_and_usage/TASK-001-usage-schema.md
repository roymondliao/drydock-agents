---
id: TASK-001
title: usage 的型別與各 adapter 的 usage 對照
status: todo
depends_on: []
---

## 目標

三個 adapter 各自把 harness 回報的用量對照到同一組型別（FR-6、FR-7）。

這個 TASK 完成後，結果仍然是攤平的；最上層的 `usage` 從各家原生的內容變成 `round` 與 `session`。這是中間狀態：skill 的 reference 要到 TASK-003 才會改，所以 TASK-001 到 TASK-003 要一起交付。

## 要修改的檔案

| 檔案 | 修改 | 設計 |
| --- | --- | --- |
| `src/drydock_agents/core/schemas.py` | 新增 `UsageCounts` 與 `Usage`；`TaskResult.usage` 換型別 | [LLD 3.2](LLD.md#32-統一的-usage-型別)、[3.4](LLD.md#34-工作紀錄的變動) |
| `src/drydock_agents/core/usage.py` | 新檔案：`total`、`counts`、`usage` | [LLD 3.5](LLD.md#35-函式)、[4.2](LLD.md#42-加總原生計數)、[4.3](LLD.md#43-組成一個範圍) |
| `src/drydock_agents/core/adapter.py` | `WorkerResult.usage` 換型別 | [LLD 3.4](LLD.md#34-工作紀錄的變動) |
| `src/drydock_agents/adapters/claude/usage.py` | 新檔案：`native_usage`，有 `round` 與 `session` | [LLD 4.4](LLD.md#44-各家的對照) |
| `src/drydock_agents/adapters/codex/usage.py` | 新檔案：`native_usage`，只有 `session` | [LLD 4.4](LLD.md#44-各家的對照) |
| `src/drydock_agents/adapters/agy/usage.py` | 新檔案：`native_usage`，只有 `session` | [LLD 4.4](LLD.md#44-各家的對照) |
| `src/drydock_agents/adapters/claude/output.py` | `parse_result` 改成呼叫 `native_usage` | [LLD 4.4](LLD.md#44-各家的對照) 的最後一張表 |
| `src/drydock_agents/adapters/codex/output.py` | `parse_jsonl_result` 改成呼叫 `native_usage` | 同一張表 |
| `src/drydock_agents/adapters/agy/output.py` | `parse_stream_result` 改成呼叫 `native_usage` | 同一張表 |
| `tests/unit/test_usage.py` | 新檔案：案例 U-1 到 U-8 | [LLD 16.3](LLD.md#163-單元測試usage) |
| `tests/unit/test_claude.py` | 案例 A-1 | [LLD 16.3](LLD.md#163-單元測試usage) |
| `tests/unit/test_codex.py` | 案例 A-2、A-4 | [LLD 16.3](LLD.md#163-單元測試usage) |
| `tests/unit/test_agy.py` | 案例 A-3 | [LLD 16.3](LLD.md#163-單元測試usage) |

## 實作

依上表的設計章節實作。邊界情況依 [LLD 7.1](LLD.md#71-usage)。

- 每個 adapter 的 `usage.py` 開頭的說明寫明哪些是量測的、哪些是推定的（[LLD 13.1](LLD.md#131-要維持的慣例)）。
- `core/usage.py` 只依呼叫端傳入的鍵取值；共用模型的 input_tokens 等名稱也可能與原生名稱相同。
- 測試用的原生資料與預期的數字照 LLD 16.3 的表，不要換成別的數字。
- A-1 到 A-3 是既有的測試：只改測試用的原生 usage 與對 usage 的斷言，其他斷言都保留。

本任務不修改其他檔案。整合測試沒有讀結果的 `usage`，預期不用改；如果有整合測試因為 usage 失敗，停下來回報，不要修改它。

`changes/` 底下的文件由 Claude 處理，不要動。

## 驗收條件

- [ ] 本任務變更的檔案只有上表列出的 13 個。
- [ ] LLD 16.3 的案例 U-1 到 U-8、A-1 到 A-4 都有對應的測試。
- [ ] `uv run pytest -q` 通過，沒有失敗。完整的測試約需 5 到 10 分鐘。
- [ ] `grep -n "modelUsage" src/drydock_agents/adapters/claude/output.py` 只剩取 model 名稱的那一處。
- [ ] `grep -rn "def native_usage" src` 有三行，三個 adapter 各一個。
- [ ] 不要 commit，不要執行 pre-commit，不要執行 git 指令；回報變更檔案清單與測試結果，交給 review（見 [README 的流程](README.md#流程)）。

設計和程式碼現況不符，或有設計沒有涵蓋的決定時，停下來回報確切位置，不要自行決定。
