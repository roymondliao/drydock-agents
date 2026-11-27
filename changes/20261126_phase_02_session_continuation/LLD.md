---
id: LLD-20261126-PHASE-02-SESSION-CONTINUATION
title: "Phase 2｜把下一句送回原對話，並結束任務 Low Level Design"
status: draft
---

# Phase 2｜把下一句送回原對話，並結束任務 Low Level Design

## Contract status

本文件整理本階段規劃中的契約。[System Design](./DESIGN.md) · [需求與驗收](./README.md#驗收條件)

## Session lifecycle

Main agent 從上輪回覆取得 backend、原生 session ID 與 workspace，續接時連同問題及執行選項交回 Runner。Adapter 在原 workspace 呼叫原生續接命令，每輪完整回答直接交給呼叫端。結束對話時釋放仍由 Runner 持有的資源。

## Validation matrix

| 驗證情境 | 檢查內容 |
| --- | --- |
| 以原 session 續接與查詢 | 讀取首輪的原生 session 資訊，明確傳入 CLI 或 MCP 續接；比對 main agent 收到的兩輪回答，另測原生 session 失效。 |
| 結束對話並保留成果 | 關閉後從原 workspace 開啟 worker 寫好的檔案。 |
