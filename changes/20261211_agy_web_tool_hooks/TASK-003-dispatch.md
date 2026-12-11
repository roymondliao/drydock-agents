---
id: TASK-003
title: 逐輪授權、預檢與回報
status: planned
depends_on: [TASK-001]
---

## 實作範圍

在 agy 的共同 start/resume 路徑接入唯讀預檢，設定 DRY_WORKER_WEB，更新 permissions 摘要、診斷與舊警告。

[低階設計](LLD.md)

## 驗收

- [ ] 父環境帶入 1 但本輪省略 web 時，命令明確覆寫為 0；反向亦成立。驗證 resume 採用本輪值。
- [ ] 舊 profile 缺 hook、規則遭停用或未驗證版本，web=false 時均在送出任務前失敗。檢查診斷與修復方式。web=true 可在舊 profile 依原生政策執行。
- [ ] 驗證 URL 與 MCP deny 合併、使用者原生 deny 及 context_filter；核對 web_search 欄位與警告。確認派工全程不改寫 hook。
