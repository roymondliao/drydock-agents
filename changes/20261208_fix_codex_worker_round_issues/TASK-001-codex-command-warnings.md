---
id: TASK-001
title: Codex 指令警告：沙箱失敗與沒有啟動的指令
status: done
depends_on: []
---

## 目標

Codex 的指令因沙箱失敗時，回報 `sandbox_error`，`detail` 只有指令與最多 5 行相關輸出；worker 的擴權請求被拒時，回報 `tool_permission_denied`。對應 [README](README.md#總表) 的 C-1、C-2。

> TASK-003 之後：本任務新增的兩份測試資料檔已刪除，`tests/fixtures/native/README.md` 的修改已撤回，兩個讀檔的測試改用 mock。以下保留當時的內容。

## 實作

依下列順序進行。程式與測試照抄 LLD，不要改寫。

1. 把兩份擷取的原始輸出複製到 `tests/fixtures/native/codex/`。
2. 改寫 `tests/fixtures/native/README.md`，加上這兩份輸出的來源。
3. 依 [LLD §2](LLD.md#2-srcdrydock_agentsadapterscodexoutputpy) 修改 `src/drydock_agents/adapters/codex/output.py`，共三處。
4. 依 [LLD §4](LLD.md#4-testsunittest_codexpy) 修改 `tests/unit/test_codex.py`：新增一個常數，把一個既有測試換成 LLD 的內容。

本任務不修改：`core/errors.py`、Claude 與 agy 的 adapter、skill 與 `docs/`。

## 驗收條件

- [ ] 變更的檔案只有：`src/drydock_agents/adapters/codex/output.py`、`tests/unit/test_codex.py`、`tests/fixtures/native/README.md`，以及新增的 `tests/fixtures/native/codex/approval-rejected.stdout`、`tests/fixtures/native/codex/sandbox-failures.stdout`。
- [ ] `cmp` 比對兩份測試資料與擷取的來源，沒有輸出。
- [ ] 除 `test_codex_uses_path_from_native_command_execution_denial` 外，沒有修改或刪除任何既有測試。
- [ ] `uv run pytest tests/unit -q` 通過。
- [ ] `uv run pytest tests/integration/test_worker_io.py tests/integration/test_resume.py tests/integration/test_mcp.py tests/integration/test_cli.py -q` 通過。
- [ ] 不要 commit，不要執行 pre-commit；回報變更檔案清單與兩個測試指令的結果，交給 review（見 [README 的流程](README.md#流程)）。

LLD 的程式無法套用、行號或原文和程式碼現況不符、或既有測試失敗時，停下來回報確切位置，不要自行調整。
