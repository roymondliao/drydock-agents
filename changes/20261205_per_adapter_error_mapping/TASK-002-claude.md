---
id: TASK-002
title: Claude 改用 error handler
status: completed
depends_on: [TASK-001]
---

## 目標

Claude 的原生錯誤對應移到 `adapters/claude/error_handler.py` 的規則表；`output.py` 只取出 `NativeError`。

## 實作

- 依 [LLD §3.1](LLD.md#31-srcdrydock_agentsadaptersclaudeerror_handlerpy新增) 新增 `error_handler.py`，規則表照抄。
- 依 [LLD §3.2](LLD.md#32-srcdrydock_agentsadaptersclaudeoutputpy) 修改 `output.py`：刪除 `_native_error`、新增 `_error_fields`、改寫兩處呼叫。
- 依 [LLD §9](LLD.md#9-修改既有-fixture) 修改 `tests/fixtures/profile_worker.py` 的 `FIXTURE_EXPIRED` 輸出（三個 backend 一起改）。

## 驗收條件

- [x] `adapters/claude/output.py` 不再含錯誤碼判斷，也不再匯入 `native_auth_failure`。
- [x] Claude 的 `model_unavailable` 規則沒有 `field`。
- [x] `uv run pytest tests/unit -q` 通過（`tests/unit/test_claude.py` 不修改）。
- [x] `uv run pytest tests/integration/test_worker_profiles.py tests/integration/test_resume.py tests/integration/test_worker_io.py -q` 通過。
- [x] 不要 commit；回報變更檔案清單與測試結果，交給 review（見 [README 的流程](README.md)）。
