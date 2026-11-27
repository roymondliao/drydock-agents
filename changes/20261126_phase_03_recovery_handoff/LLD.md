---
id: LLD-20261126-PHASE-03-RECOVERY-HANDOFF
title: "Phase 3｜並行任務、中斷與交接 Low Level Design"
status: draft
---

# Phase 3｜並行任務、中斷與交接 Low Level Design

## Contract status

本文件整理本階段規劃中的契約。[System Design](./DESIGN.md) · [需求與驗收](./README.md#驗收條件)

## Concurrent tasks and handoff

每次執行用自己的 workspace、原生 session 與等待中的呼叫。Runner 將回覆交還各自的 main agent。Worker 退出時傳回可確認的錯誤；Runner 中斷時由 host 回報失去連線。Main agent 檢視已有成果，決定是否重新派工或交接。

Worker 因訊號終止時，存活的 Runner 可以回傳實際訊號。程式是否已寫檔需要檢視工作目錄。Runner 本身中斷時，host 只能確認連線結束；新 Runner 無法重建上一輪的回答。

## Validation matrix

| 驗證情境 | 檢查內容 |
| --- | --- |
| 並行任務各自續接 | 以相反順序取得兩個任務的回覆，再按各自的原生 session 追問。另使其中一個 session 失效。 |
| 向呼叫端回報中斷 | 分別終止 worker 與 Runner，核對 main agent 可取得的訊息及已產生的工作檔案。 |
| 依派工方決定交接 | 保留一個對話並為另一個建立接手 task，比對新舊 session 與回覆。 |
