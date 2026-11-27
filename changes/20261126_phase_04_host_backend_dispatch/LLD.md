---
id: LLD-20261126-PHASE-04-HOST-BACKEND-DISPATCH
title: "Phase 4｜在不同 host 派工給可用的 backend Low Level Design"
status: draft
---

# Phase 4｜在不同 host 派工給可用的 backend Low Level Design

## Contract status

本文件整理本階段規劃中的契約。[System Design](./DESIGN.md) · [需求與驗收](./README.md#驗收條件)

## Host and backend integration

提供三個 host 的原生 plugin 封裝與安裝資料。Codex 走共用 discovery。Adapter 提供原生模型與 effort 參數、dry 工具請求、完整輸出解析及指定 session 續接。沿用前面切片的私有 cwd、原生權限邊界、任務與驗收素材。agy worker adapter 排在 v1.1。

## 選用實驗：Skills over MCP

沿用同一份派工 SKILL.md。在測試 host 註冊本機 MCP server（既有 host 設定或 plugin 皆可），停用本機派工 skill 副本。以 FastMCP 4.2 的 skill provider 發布資源，在 Claude Code、Codex、agy 各開一個新 host session，逐項記錄下列結果。

| 觀察項目 | 證據 |
| --- | --- |
| 發現與讀取 | 記錄 host 版本、實際協定、是否協商 Skills extension、能否透過 skills/list 或一般 MCP resource 找到並讀取 skill。未揭露的能力標成未知。 |
| 實際使用 | 在測試 session 僅提供 MCP 來源的派工指引。提出一則自然語言任務，觀察 host 是否讀取指引、呼叫 dry-worker 工具並拿到全文，再核對 worker 有效工具與上下文。 |
| 發行決定 | 逐 host 記錄結果。能可靠使用 MCP 來源的 host 才考慮採用；其餘沿用原生 plugin 隨附的 skill。若發行物依賴 4.2 介面，同步調整相依下限與 lockfile。 |

本實驗獨立於三個 host 的原生 plugin 派工驗收。[官方 Skills over MCP](https://gofastmcp.com/docs/servers/skills)

## Validation matrix

| 驗證情境 | 檢查內容 |
| --- | --- |
| 接入 Codex worker | 對 Claude Code 與 Codex 使用相同任務與隔離素材。 |
| 從各 host 安裝及派工 | 比較純 CLI、原生 plugin 與跨 harness 的實際派工紀錄。 |
