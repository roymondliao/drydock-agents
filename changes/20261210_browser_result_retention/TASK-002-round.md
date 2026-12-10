---
id: TASK-002
title: 輪次與 attempt 的生命週期
status: planned
depends_on: [TASK-001]
---

## 實作範圍

在 round.py 發布結果與同 UUID 通道，接入 001 的輪次鎖。host.py 在測試啟動與回收記錄狀態。保留現有 normal、timeout、取消和啟動失敗路徑；逐一確認程序、通道與鎖的收尾順序。

[低階設計與任務依賴](LLD.md)

## 驗收

- [ ] 實際執行成功、失敗及同輪重試，確認既有 log_path、artifacts 和 launcher 行為，配對通道在收尾後消失。
- [ ] 在 launch 前、launch 後記 PGID 前、running 與 reap 階段注入中斷，驗證落盤狀態不會把可能存活的群組記為停止。
- [ ] 模擬維護資料寫入失敗與通道清理失敗，驗證既有 worker 回覆契約，且缺少確認的輪次不會取得 finished_at。
