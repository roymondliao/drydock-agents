---
id: TASK-004
title: 拆分 Agy adapter
status: completed
---

## 拆分 Agy adapter

前置任務：TASK-001。實作細節見 [LLD](LLD.md)。

## 工作內容

拆出 workspace_access、protocol、output、共用原生診斷和 web plugin。調整 _global_rules 的測試匯入及原生 fixture 的 profile 注入位置。

## 驗收條件

- [x] test_agy.py 通過。核對 global deny 保存、scope 替換、不同 conversation ID 時不送 stdin，以及警告與部分輸出的解析。以 test_agy_workspace_access_native.py 驗證 scope。

## 驗證證據

- 保留原有 `AgyAdapter` 匯出與註冊表。Deny 依原生全域規則、`mcp(*)` 和 Drydock 的 URL 規則排列並保序去重。Scope 的 allow 依原生全域規則及本輪目錄規則排列，每輪只產生一份 settings。
- 權限查詢與串流輸出使用同一組原生診斷。續接交握與輸出共用事件解碼及 conversation ID 驗證。單元測試替身改到權限查詢模組，原生 loopback 對權限查詢和派工兩個位置都注入 profile。
- 單元與 CLI／MCP fixture 組合 **60 passed**，涵蓋 web 開／關、舊 deny 的保留、conversation ID 不符時拒送 prompt、部分輸出與警告、取消與逾時。
- Agy **1.5.22** 原生組合 **4 passed**。Live 測試從 B 的 worktree 執行外部唯讀 uv Python，核對 cwd、`TMPDIR` 與拒絕寫入的工具結果。Loopback 核對同一 conversation 的 A → B → 省略授權、原有全域 allow／deny 及 profile JSON 結構。兩項隔離 profile 測試確認缺少認證時直接拒絕。
- Agy 套件與修改過的測試檔通過 Ruff 格式、lint、ty 和 `git diff --check`。

```sh
.venv/bin/python -m pytest -q tests/unit/test_{codex,claude,agy}.py \
  tests/integration/test_agy_worker.py \
  'tests/integration/test_worker_profiles.py::test_profiles_cross_entry_from_different_host_cwds[agy]'

DRY_WORKER_TEST_NATIVE_AGY=1 \
  DRY_WORKER_TEST_AGY_RUNTIME="$HOME/.local/share/uv/python/cpython-3.12.12-macos-aarch64-none" \
  .venv/bin/python -m pytest -q --tb=short \
  tests/integration/test_agy_{workspace_access_native,native_profile}.py
```
