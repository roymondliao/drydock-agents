---
id: TASK-004
title: Codex App Server 分頁與對話樹
status: done
depends_on: [TASK-001, TASK-002]
---

## 派工交接

先讀 [派工與交接](LLD.md#派工與交接) 和 [共用介面](LLD.md#共用介面由誰交付)。使用 001 的計畫型別及 002 的 apply_profile。交付 CodexCleaner.scan、list_threads、ThreadRecord、build_groups 與可供 005 重用的假 server。保留未篩選記錄。

在 checkout 根目錄執行，回報測試結果與未驗證項目。

```bash
.venv/bin/python -m pytest -q tests/unit/test_codex_cleanup_list.py
```

## 實作範圍

新增 `src/drydock_agents/adapters/codex/cleanup.py`、`cleanup_protocol.py` 和 `tests/unit/test_codex_cleanup_list.py`。依 [LLD 的 stdio 流程](LLD.md#codex-本機-app-server) 使用 Command.exchange_input 與 run_process。完成專用儲存位置預檢、初始化、分頁、通知分流、時間標準化及建立候選樹。此任務不送出 thread/delete。

## 驗收

- [x] 模擬設定指向外部 sqlite_home、log_dir 或符號連結。任何隔離失敗在啟動前阻擋，正常案例使用專用 CODEX_HOME 與受控 cwd。
- [x] 以假 server 驗證分塊輸入、大於預設行長的合法頁、截斷訊框、通知插入、錯誤 ID、重複 cursor、逾時、EOF 與取消回收。缺頁不能產生可執行的殘缺計畫。
- [x] 重現[原生四筆資料](VALIDATION.md#codex-分頁與連帶刪除)，每頁一筆，含封存孫對話。parentThreadId 為 null 時仍能由 source 還原，孫對話一天前更新使整組保留。
- [x] 測父欄位矛盾、缺邊、循環、重複及跨根重疊、未知狀態與跨 provider。確認 forkedFromId 沒有被當成衍生子對話，原生 preview 不進入報告。

## 驗收紀錄

見[整合驗收與回歸測試](ACCEPTANCE.md)。
