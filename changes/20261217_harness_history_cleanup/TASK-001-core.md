---
id: TASK-001
title: 清理契約與兩階段協調器
status: done
depends_on: []
---

## 派工交接

先讀 [派工與交接](LLD.md#派工與交接) 和 [共用介面](LLD.md#共用介面由誰交付)。僅依賴現有 settings。用測試替身實作 ProfileAccess、UI 與 cleaner，不匯入後續檔案。交付可直接匯入的共用型別與協調器。

在 checkout 根目錄執行，回報測試結果與未驗證項目。

```bash
.venv/bin/python -m pytest -q tests/unit/test_cleanup_core.py
```

## 實作範圍

新增 `src/drydock_agents/core/cleanup.py` 與 `tests/unit/test_cleanup_core.py`。依 [LLD 內部契約](LLD.md#內部契約) 定義 Window、ProfileKey、Candidate、Plan、Notice、GroupResult 及 Cleaner。由呼叫端注入 registry、profile 開啟與鎖介面、時鐘和 UI 回呼。先以替身完成協調流程，真實鎖由 [002](TASK-002-profile-lock.md) 接入。

沿用 [settings.py](../../src/drydock_agents/core/settings.py) 的清單與覆寫規則。實作期限解析、選取、逐家掃描、公開摘要、一次確認與原計畫執行。每組結果保留局部進度，例外不將原生輸出帶入摘要。此任務不公開 CLI。

## 驗收

- [x] 固定時鐘測試截止前後一奈秒、相等、秒與分鐘跨界。拒絕空值、零、負數、小數、非 ASCII 數字、非 d 單位及溢位。錯誤時不存取 profile。
- [x] 覆蓋明確選取停用 backend、環境覆寫、預設清單、空清單及未知名稱。確認每家使用相同 Window。
- [x] 預覽、無候選、拒絕、EOF 均不執行。兩家有候選只確認一次。執行只接收原計畫，重複組與越界結果不計為成功。
- [x] 模擬單家失敗、產生器中斷、未知大小及未知結果。驗證已完成數量不丟失、下一家仍可執行、取消後不開新組、結果不含敏感字串。

## 驗收紀錄

見[整合驗收與回歸測試](ACCEPTANCE.md)。
