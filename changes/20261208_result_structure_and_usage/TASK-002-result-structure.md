---
id: TASK-002
title: 結果的結構、CLI、MCP 與測試的搬移
status: todo
depends_on: [TASK-001]
---

## 目標

main agent 收到的結果從攤平改成三層（FR-1 到 FR-5、FR-8）。工作紀錄 `TaskResult` 維持攤平，新增 `reported_model`，由 `TaskResult.result()` 在輸出時轉換；CLI 與 MCP 都輸出轉換後的結果。

## 要修改的檔案

程式，共四個：

| 檔案 | 修改 | 設計 |
| --- | --- | --- |
| `src/drydock_agents/core/schemas.py` | 新增 `RoundError`、`RoundRequest`、`RoundMetadata`、`RoundResult`；`TaskResult` 多 `reported_model` 與 `result()` | [LLD 3.3](LLD.md#33-結果的型別)、[3.4](LLD.md#34-工作紀錄的變動)、[4.5](LLD.md#45-工作紀錄轉成結果)、[4.6](LLD.md#46-raw_output-的判斷) |
| `src/drydock_agents/core/runner.py` | `_collect_native`：harness 回報的 model 寫進 `reported_model`，不再覆蓋 `model` | [LLD 6.1](LLD.md#61-模組之間的介面) |
| `src/drydock_agents/interfaces/cli.py` | `_result` 先轉換，再輸出 | [LLD 6.3](LLD.md#63-cli) |
| `src/drydock_agents/interfaces/mcp_server.py` | `run_round` 回傳轉換後的結果；`start` 的說明文字改一句 | [LLD 6.4](LLD.md#64-mcp) |

測試：

| 檔案 | 修改 | 設計 |
| --- | --- | --- |
| `tests/unit/test_worker_contract.py` | 案例 C-1、C-2、C-3 | [LLD 16.4](LLD.md#164-單元測試轉換) |
| `tests/unit/test_runner.py` | 案例 R-1 | [LLD 16.4](LLD.md#164-單元測試轉換) |
| `tests/integration/test_worker_io.py` | 案例 I-1、I-2、I-3；其餘的讀取依對照規則 | [LLD 16.5](LLD.md#165-整合測試)、[16.6](LLD.md#166-既有測試的搬移) |
| `tests/integration/` 的 `test_agy_worker.py`、`test_browser_contract.py`、`test_cli.py`、`test_mcp.py`、`test_recovery.py`、`test_resume.py`、`test_worker_onboarding.py`、`test_worker_profiles.py` | 只換讀取的位置 | [LLD 16.6](LLD.md#166-既有測試的搬移) |
| `tests/integration/` 的 `test_browser_host_acceptance.py`、`test_browser_native_channels.py`、`test_browser_native_policy.py`、`test_codex_native_stream.py`、`test_codex_workspace_access_native.py`、`test_worker_io_native.py` | 平常略過，`pytest` 不會告訴你有沒有改對：逐行讀過，只換讀取的位置 | [LLD 16.6](LLD.md#166-既有測試的搬移) |
| `tests/integration/` 的 `codex_acceptance.py`、`codex_worker_acceptance.py`、`host_plugin_acceptance.py`、`plugin_distribution_acceptance.py`、`recovery_acceptance.py`、`session_acceptance.py` | 手動執行的腳本，`pytest` 不會執行：逐行讀過，只換讀取的位置 | [LLD 16.6](LLD.md#166-既有測試的搬移) |

## 實作

依上表的設計章節實作。邊界情況依 [LLD 7.2](LLD.md#72-response-與-raw_output) 與 [7.3](LLD.md#73-model)。

`start` 工具的說明文字是 main agent 會讀到的內容，照抄：

原文

```text
A completed worker result includes a format-validated structured_response and its answer text.
```

改成

```text
A completed worker result has a format-validated response with the answer and its artifacts.
```

這句話在程式裡跨了兩行；換行的位置依程式的排版，文字不變。

修改測試時：

- 每一個斷言都要保留，只改讀取的位置。不要刪除斷言，也不要把比對改得比較寬鬆。
- 讀工作紀錄屬性的測試不用改（`Runner.run()` 回傳的物件，例如 `result.structured_response`）。
- 後兩類檔案裡用欄位名稱找到的行不一定要改：其中有測試用的原生資料，也有讀工作紀錄屬性的地方。
- 對照規則沒有涵蓋、或不確定該對到哪個新位置時，停下來回報那一行，不要自行決定。

本任務不修改 `plugins/`、`docs/` 與根目錄的 README（那是 TASK-003）。`changes/` 底下的文件由 Claude 處理，不要動。

## 驗收條件

- [ ] `src/` 之下變更的檔案只有上表的四個。
- [ ] LLD 16.4 與 16.5 的案例都有對應的測試。
- [ ] `uv run pytest -q` 通過，沒有失敗。完整的測試約需 5 到 10 分鐘。
- [ ] 檢查 `rg -n structured_response src` 的命中處，確認只用於內部工作紀錄與轉換。C-1 比對完整輸出，確認沒有同名對外欄位。
- [ ] 測試讀取對外輪次結果時使用新欄位，並保留對內部工作紀錄與舊鍵缺席的檢查。
- [ ] `grep -n "result()" src/drydock_agents/interfaces/cli.py src/drydock_agents/interfaces/mcp_server.py` 各有一行，就是呼叫轉換的那一處。
- [ ] 回報每個修改過的測試檔。後兩類檔案另外回報：每個檔案改了哪幾行、哪些候選行判斷不用改。
- [ ] 回報不是單純換位置的修改（預期只有 C-1 到 C-3、R-1、I-1 到 I-3）。
- [ ] 不要 commit，不要執行 pre-commit，不要執行 git 指令；回報變更檔案清單與測試結果，交給 review（見 [README 的流程](README.md#流程)）。

設計和程式碼現況不符，或有設計沒有涵蓋的決定時，停下來回報確切位置，不要自行決定。
