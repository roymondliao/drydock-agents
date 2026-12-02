---
id: TASK-004
title: 接上 agy 工作目錄、暫存及外部 runtime
status: planned
depends_on: [TASK-001]
---

## 目標

透過 agy 本輪原生參數設定專案路徑，並釐清外部直譯器可用的最小權限。[LLD](LLD.md#agy)

## 實作

- 追加明確可寫目錄的 `--add-dir`。驗證 `--settings` 的限定 `read_file` 規則能否在原生 sandbox 中啟動 worktree venv 所指向的 uv Python，並完成最小測試。
- 依原生合併行為更新現有 `/permissions` 查詢與一次性 settings 產生。涵蓋擴充前已生效的 allow、全域 deny 和 dry deny；測試 Web 模式與 session 清理。
- 驗證 agy 加入多個目錄後的 shell cwd。`--conversation` 續接仍先確認原生 ID 才送入新 prompt。

## 驗收條件

- [ ] 只加入 worktree 時可辨認傳入 runtime 的執行阻礙。加上支援的 runtime 讀取規則後，使用原生 sandbox 從 worktree 跑完最小測試。
- [ ] 驗證 runtime 權限未把直譯器目錄轉成額外可寫 workspace。若該原生版本無法表達所需 scope，回報待支援組合及原生證據。
- [ ] 寫檔成功、shell 被拒與測試完成均有可區分的證據。續接維持原生 session、逐輪選項及既有 deny 行為。
