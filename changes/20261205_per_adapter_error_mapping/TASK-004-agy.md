---
id: TASK-004
title: agy 改用 error handler
status: completed
depends_on: [TASK-001]
---

## 目標

`adapters/agy/diagnostics.py` 改名為 `error_handler.py`，原生錯誤對應改為規則表；輸出解析與權限查詢都使用它。

## 實作

- 依 [LLD §5.1](LLD.md#51-srcdrydock_agentsadaptersagyerror_handlerpy由-diagnosticspy-改名) 以 `git mv` 改名，`failure_detail` 不變，`native_error` 改為規則表，新增 `auth_failure`。
- 依 [LLD §5.2](LLD.md#52-呼叫端) 修改 `adapters/agy/output.py` 與 `adapters/agy/workspace_access.py` 的匯入與呼叫。

## 驗收條件

- [x] `src/` 中沒有 `adapters.agy.diagnostics` 的引用。
- [x] `adapters/agy/error_handler.py` 與 `adapters/agy/workspace_access.py` 都不再匯入 `native_auth_failure`。
- [x] `uv run pytest tests/unit -q` 通過（`tests/unit/test_agy.py` 不修改）。
- [x] `uv run pytest tests/integration/test_worker_profiles.py tests/integration/test_resume.py tests/integration/test_worker_io.py -q` 通過。
- [x] 不要 commit；回報變更檔案清單與測試結果，交給 review（見 [README 的流程](README.md)）。
