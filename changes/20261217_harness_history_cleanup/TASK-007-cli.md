---
id: TASK-007
title: CLI 參數、確認與三家 adapter 註冊
status: done
depends_on: [TASK-003, TASK-005, TASK-006]
---

## 派工交接

先讀 [派工與交接](LLD.md#派工與交接) 和 [共用介面](LLD.md#共用介面由誰交付)。確認三家 cleaner、AccountProfiles 與 run_cleanup 均在同一 checkout。交付 CLEANERS、UI 及 cleanup 命令。註冊採延遲 factory，help 不呼叫 Discovery。

在 checkout 根目錄執行，回報測試結果與未驗證項目。

```bash
.venv/bin/python -m pytest -q tests/integration/test_cleanup_cli.py tests/integration/test_cli.py
```

## 實作範圍

在 [adapters/__init__.py](../../src/drydock_agents/adapters/__init__.py) 註冊 CLEANERS，於 [interfaces/cli.py](../../src/drydock_agents/interfaces/cli.py) 接上 [LLD 的確認流程](LLD.md#期限選擇與確認) 與[退出碼](LLD.md#執行與結果狀態)。加入 `tests/integration/test_cleanup_cli.py`。不新增 MCP tool、排程、保留設定或免確認選項。

## 驗收

- [x] 兩層 help 提示必填格式和範例，help 不需要 profile。預覽與一般執行都測缺參數、缺值、錯誤格式及溢位，退出 2，不掃描。
- [x] 驗證省略 backend 依生效清單、明確指定只碰該家、沒有設定時提供指引。測 DRY_WORKER_DEPTH 防護與未知 backend。
- [x] 透過 PTY 驗證先看到警告與摘要、一次同意多家、空白與 n 拒絕、Ctrl+C 回傳 130。無終端、EOF 及管線 yes 均不刪除。預覽和零候選不要求確認。
- [x] 顯示每家候選、刪除、跳過、失敗、未明及大小。混合成功與失敗退出 1，正常完成退出 0。以敏感測試字串檢查 stdout 和 stderr。

## 驗收紀錄

見[整合驗收與回歸測試](ACCEPTANCE.md)。
