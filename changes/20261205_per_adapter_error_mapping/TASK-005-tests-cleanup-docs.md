---
id: TASK-005
title: 測試資料、登入失敗測試、刪除共用 regex 與文件
status: pending
depends_on: [TASK-002, TASK-003, TASK-004]
---

## 目標

以真實輸出驗證登入失敗的新行為，刪除 core 的 `native_auth_failure`，更新長期文件，並通過完整驗證。

## 實作

1. 依 [LLD §8](LLD.md#8-測試資料) 把 `evidence/` 原樣複製到 `tests/fixtures/native/`，新增其 README。
2. 依 [LLD §9](LLD.md#9-修改既有-fixture) 修改 `tests/fixtures/profile_worker.py` 的 `FIXTURE_EXPIRED` 輸出。
3. 依 [LLD §10.2](LLD.md#102-testsunittest_error_handlerspy)、[§10.3](LLD.md#103-testsunittest_native_authpy) 新增 `tests/unit/test_error_handlers.py`、`tests/unit/test_native_auth.py`。
4. 依 [LLD §6](LLD.md#6-srcdrydock_agentscoreerrorspy) 刪除 `native_auth_failure`。
5. 依 [LLD §7](LLD.md#7-docssystem-designmd) 更新 `docs/System-Design.md`。
6. 依 [LLD §11](LLD.md#11-驗證) 執行完整驗證。

## 驗收條件

- [ ] [README 的驗收條件](README.md#驗收條件) 全部成立。
- [ ] 除 `tests/fixtures/profile_worker.py` 外，沒有修改任何既有測試檔。
- [ ] LLD §11 的指令全部通過，`grep` 無結果。
- [ ] 不要 commit；回報變更檔案清單與測試結果，交給 review（見 [README 的流程](README.md)）。
