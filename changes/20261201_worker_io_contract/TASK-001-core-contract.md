---
id: TASK-001
title: 定義共用任務格式、答案格式與診斷
status: implemented
---

## Goal

提供可獨立測試的 Core 契約，供三家 adapter 和 CLI/MCP 使用。[LLD §1、§4](LLD.md)

## Implementation

- 在 core 定義 WorkerRequest、WorkerResponse、固定 schema 產生方式與 worker 訊息編碼。
- 擴充 WorkerResult 與 TaskResult，區分原生候選答案、已驗證物件與可交付全文；在 Runner 終態路徑集中驗證、分類並保留錯誤 detail。
- 在單元測試用 adapter 替身覆蓋成功、缺欄位、非 JSON、錯型別、額外欄位、部分文字、程序失敗與 binding 矛盾。確認語意不正確但格式有效仍交付。

## Acceptance criteria

- [x] 同一模型負責產生與驗證 response schema；不讓呼叫方指定 schema。
- [x] 格式錯誤含 code 與欄位，已知執行失敗保留原生診斷；schema 失敗不遮蓋原始失敗或造成重派。
- [x] 保留舊 response 字串、退出事實、可用的 workspace 與可信的 session；無新增 runner 歷史。

原生回傳的 session ID 與 resume 輸入使用同一套 UUID 驗證。首輪與續接的無效 binding 已通過獨立複驗。[驗收紀錄](ACCEPTANCE.md#獨立-review-與修正)
