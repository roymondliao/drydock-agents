---
id: TASK-004
title: 拆分 Agy adapter
status: pending
---

## 拆分 Agy adapter

前置任務：TASK-001。實作細節見 [LLD](LLD.md)。

## 工作內容

拆出 workspace_access、protocol、output、共用原生診斷和 web plugin。調整 _global_rules 的測試匯入及原生 fixture 的 profile 注入位置。

## 驗收條件

- [ ] test_agy.py 通過。核對 global deny 保存、scope 替換、不同 conversation ID 時不送 stdin，以及警告與部分輸出的解析。以 test_agy_workspace_access_native.py 驗證 scope。
