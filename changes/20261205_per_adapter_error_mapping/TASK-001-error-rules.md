---
id: TASK-001
title: 新增 core 的規則機制
status: completed
depends_on: []
---

## 目標

新增 `src/drydock_agents/core/error_rules.py`，提供不含任何 harness 說法的規則機制。

## 實作

- 依 [LLD §2](LLD.md#2-srcdrydock_agentscoreerror_rulespy新增) 實作 `UNVERIFIED`、`NativeError`、`ErrorRule`、`contains`、`starts_with`、`pattern`、`field_in`、`all_of`、`any_of`、`resuming`、`classify`、`matches`。
- 依 [LLD §10.1](LLD.md#101-testsunittest_error_rulespy) 新增 `tests/unit/test_error_rules.py`。
- 本任務不修改任何 adapter，也不刪除 `native_auth_failure`。

## 驗收條件

- [x] `core/error_rules.py` 不含任何 harness 的說法、欄位名稱或欄位值。
- [x] `uv run pytest tests/unit -q` 通過。
- [x] 不要 commit；回報變更檔案清單與測試結果，交給 review（見 [README 的流程](README.md)）。
