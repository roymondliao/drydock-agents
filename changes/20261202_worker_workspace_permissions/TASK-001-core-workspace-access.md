---
id: TASK-001
title: 定義逐輪 workspace access 契約
status: completed
---

## 目標

建立共用的欄位、路徑驗證與 Runner 接線，供三家 adapter 使用。[LLD](LLD.md)

## 實作

- 在 `StartRequest` 加入嚴格的 `WorkspaceAccess`，讓 `ResumeRequest` 繼承。以共用驗證產生巢狀欄位診斷。
- 在 Runner 準備階段解析各路徑，保留私有 workspace binding，把規範化的逐輪選項傳到 `prepare_command`。尚未支援逐輪授權的 adapter 回 `workspace_access_unsupported`。
- 重用 `Command.env_overrides`、現有 `permissions` 和 `Diagnostic`。Runner 回報請求的授權範圍，實際可用權限由原生工具結果判定。

## 驗收條件

- [x] 合法的目錄、空格路徑、明確指定的符號連結與重複項都有固定解析行為。不存在的目錄、相對路徑及錯誤型別回對應欄位，零次派工。
- [x] `workspace_access` 是執行選項。依現有 `WorkerRequest.message()` 驗證送出的文字；續接沿用既有原生 binding 和私有 cwd。
- [x] 兩個併發 round 各自傳送自己的路徑和 `TMPDIR`。普通派工及取消、逾時的清理測試通過。
