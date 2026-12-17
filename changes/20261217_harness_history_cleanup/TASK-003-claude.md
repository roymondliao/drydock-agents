---
id: TASK-003
title: Claude Code 白名單掃描與逐檔刪除
status: done
depends_on: [TASK-001, TASK-002]
---

## 派工交接

先讀 [派工與交接](LLD.md#派工與交接) 和 [共用介面](LLD.md#共用介面由誰交付)。使用 001 的 Cleaner 契約和 002 的 ProfileHandle 開啟流程。交付 ClaudeCleaner()。不修改共用契約或 registry。

在 checkout 根目錄執行，回報測試結果與未驗證項目。

```bash
.venv/bin/python -m pytest -q tests/unit/test_claude_cleanup.py
```

## 實作範圍

新增 `src/drydock_agents/adapters/claude/cleanup.py` 及 `tests/unit/test_claude_cleanup.py`。實作 [Claude 檔案清單](LLD.md#claude-code-檔案清單) 的主檔索引、白名單遍歷、不可變指紋、重驗與刪除。無須啟動 Claude、讀取聊天內容或改寫 settings.json。第一版保留 file-history 並註明未納入估算，依據見[快照驗證](VALIDATION.md#claude-code-快照)。

## 驗收

- [x] 同專案放入過期、近期、恰好到期的主檔。另測重複 UUID、無主檔資料及備份。主檔、子對話、工具輸出與 MCP 檔案任一較新時保留整組。
- [x] 過期且未完成的 MCP 任務檔可清理，無遠端查詢。透過檔案操作紀錄驗證不列舉 UUID 目錄、不開啟白名單外路徑。新增其他目錄不改變計畫，父目錄仍非空時主檔照常刪除。
- [x] 驗證白名單內連結、檔案替換、成員增減、掃描權限錯誤與共享快照。核對 profile 外檔案、記憶及交付產物保持原樣。
- [x] 注入第二個 unlink 失敗與取消，核對已刪及剩餘數、保留主檔、重跑可收尾。順序為子檔、空目錄、主檔。

## 驗收紀錄

見[整合驗收與回歸測試](ACCEPTANCE.md)。
