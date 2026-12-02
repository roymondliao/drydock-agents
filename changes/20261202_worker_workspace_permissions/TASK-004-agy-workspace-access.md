---
id: TASK-004
title: 接上 agy 工作目錄、暫存及外部 runtime
status: completed
depends_on: [TASK-001]
---

## 目標

透過 agy 本輪原生參數設定專案路徑，並釐清外部直譯器可用的最小權限。[LLD](LLD.md#agy)

## 實作

- 使用一次性 `--settings` 的精確 `write_file` 及 `read_file` 規則。原生驗收確認 `--add-dir` 在續接會保留 A 的權限，故採用每輪獨立的設定。驗證唯讀 runtime 可啟動 venv 所指向的 uv Python 並完成測試。
- 依原生合併行為更新現有 `/permissions` 查詢與一次性 settings 產生。涵蓋擴充前已生效的 allow、全域 deny 和 dry deny；測試 Web 模式與 session 清理。
- 驗證 agy 加入多個目錄後的 shell cwd。`--conversation` 續接仍先確認原生 ID 才送入新 prompt。

## 驗收條件

- [x] 只加入 worktree 時可辨認 runtime 的執行阻礙。加上 runtime 讀取規則後，使用原生 sandbox 從 worktree 跑完最小測試。
- [x] 原生 sandbox 拒絕 runtime 寫入。待支援版本及原生證據見 [ACCEPTANCE](ACCEPTANCE.md)。
- [x] 寫檔成功、shell 被拒與測試完成有獨立證據。原生 loopback 驗證同一 session 逐輪縮小範圍及既有 deny 行為。
