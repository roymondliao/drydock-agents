---
id: TASK-004
title: 跨入口驗收與使用說明
status: planned
depends_on: [TASK-002, TASK-003]
---

## 實作範圍

從可安裝的 wheel 驗收初始化與實際 CLI、MCP 入口，並更新 Dry-Mode-Worker.md、Worker-Profiles.md 的操作方式與舊版升級說明。正式回歸測試放在 tests/。

[低階設計](LLD.md)

## 驗收

- [ ] 從 repo 外執行安裝版 dry-worker init，確認套件規則存在、skip login 能補裝；原本的舊 profile 可以重試任務。
- [ ] 用 CLI 與 MCP 覆蓋省略、開啟與關閉，核對跨入口 resume 雙向切換及兩個 worker 共用 profile 的並行決策。
- [ ] 以暫存 HOME 與本機模型服務驗證 search_web 在關閉時被拒、開啟時到達下一條 deny。確認 read_file 正常，分別記錄另外四個工具是否由該版本提供。
- [ ] 記錄測試環境、命令與結果。使用文件要列出診斷補救、手動使用專用 HOME 時的預設行為，以及 hook 執行失敗的保證邊界。
