---
id: TASK-003
title: Codex 改用 error handler
status: completed
depends_on: [TASK-001]
---

## 目標

Codex 的原生錯誤對應移到 `adapters/codex/error_handler.py` 的規則表；`output.py` 只取出 `NativeError`。

## 實作

- 依 [LLD §4.1](LLD.md#41-srcdrydock_agentsadapterscodexerror_handlerpy新增) 新增 `error_handler.py`，規則表照抄。
- 依 [LLD §4.2](LLD.md#42-srcdrydock_agentsadapterscodexoutputpy) 修改 `output.py`：刪除 `_native_error`、改寫兩處呼叫。

## 驗收條件

- [x] `adapters/codex/output.py` 不再含錯誤碼判斷，也不再匯入 `native_auth_failure`。
- [x] `configuration_invalid` 的結果與 `main` 相同：有 `reason`、`setting`、`path` 組成的訊息，`field`、`value`、`model` 都是 `None`。
- [x] `uv run pytest tests/unit -q` 通過（`tests/unit/test_codex.py` 不修改）。
- [x] `uv run pytest tests/integration/test_worker_profiles.py tests/integration/test_resume.py tests/integration/test_worker_io.py -q` 通過。
- [x] 不要 commit；回報變更檔案清單與測試結果，交給 review（見 [README 的流程](README.md)）。
