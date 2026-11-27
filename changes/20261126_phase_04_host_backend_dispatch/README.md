---
id: FEATURE-20261126-PHASE-04-HOST-BACKEND-DISPATCH
title: "Phase 4｜在不同 host 派工給可用的 backend"
status: planned
created: 2026-11-26
depends_on: []
related_features: [FEATURE-20261126-PHASE-01-ISOLATED-RESPONSE]
scope:
  - codex-worker
  - host-plugins
---

# Phase 4｜在不同 host 派工給可用的 backend

## 需求目標

讓 Claude Code、Codex 與 agy host 安裝共用派工 skill。加入 Codex worker adapter，讓 main agent 可以選擇 Claude Code 或 Codex worker，透過同一組操作取得回覆與續接。[Plugin 發行方式](../../docs/Dry-Mode-Worker.md#在-main-agent-安裝派工-skill)

## 文件與閱讀順序

| 文件 | 責任 | 狀態 |
| --- | --- | --- |
| [README](./README.md) | 需求、範圍、整體驗收與 task 相依關係 | planned |
| [System Design](./DESIGN.md) | 系統邊界與元件責任 | draft |
| [LLD](./LLD.md) | 介面、執行流程與驗證契約 | draft |
| `TASK-*.md` | 各項實作、檔案範圍與驗收 | planned |

## 功能需求

提供三個 host 的原生 plugin 封裝與安裝資料。Codex 走共用 discovery。Adapter 提供原生模型與 effort 參數、dry 工具請求、完整輸出解析及指定 session 續接。沿用前面切片的私有 cwd、原生權限邊界、任務與驗收素材。agy worker adapter 排在 v1.1。

## 設計決策與實作任務

| Task | 交付範圍 | 前置依賴 | 狀態 |
| --- | --- | --- | --- |
| [TASK-001](./TASK-001-codex-worker.md) | 接入 Codex worker | 無 | planned |
| [TASK-002](./TASK-002-host-plugins.md) | 從各 host 安裝及派工 | 無 | planned |

## 驗收條件

- [ ] 在有 shell 權限的 host 驗證純 CLI 路徑：安裝本機 plugin 指引，停用 dry-worker 的 MCP 連線，從新 session 透過 CLI 查詢 backend、派工並取回全文。另以未安裝 plugin 的環境直接執行已安裝的 CLI，確認命令可獨立使用。派工 skill 只載入 main-agent host。
- [ ] 各 host 驗證其原生 plugin 安裝與派工路徑，記錄使用 CLI 或 MCP。
- [ ] 兩個 worker backend 各能完成首次派工、同 session 追問、查詢與結束。至少示範一次 host 與 worker 使用不同 harness。
- [ ] 對每個 backend 核對實際工具、檔案與網路邊界、有效模型與 effort，以及設定錯誤、session 失效與程序中斷。記錄 host、CLI 版本、安裝方式與各路徑結果。

## 選用實驗：Skills over MCP

沿用同一份派工 SKILL.md。在測試 host 註冊本機 MCP server（既有 host 設定或 plugin 皆可），停用本機派工 skill 副本。以 FastMCP 4.2 的 skill provider 發布資源，在 Claude Code、Codex、agy 各開一個新 host session，逐項記錄下列結果。

| 觀察項目 | 證據 |
| --- | --- |
| 發現與讀取 | 記錄 host 版本、實際協定、是否協商 Skills extension、能否透過 skills/list 或一般 MCP resource 找到並讀取 skill。未揭露的能力標成未知。 |
| 實際使用 | 在測試 session 僅提供 MCP 來源的派工指引。提出一則自然語言任務，觀察 host 是否讀取指引、呼叫 dry-worker 工具並拿到全文，再核對 worker 有效工具與上下文。 |
| 發行決定 | 逐 host 記錄結果。能可靠使用 MCP 來源的 host 才考慮採用；其餘沿用原生 plugin 隨附的 skill。若發行物依賴 4.2 介面，同步調整相依下限與 lockfile。 |

本實驗獨立於三個 host 的原生 plugin 派工驗收。[官方 Skills over MCP](https://gofastmcp.com/docs/servers/skills)

## Delivery evidence

待驗收。
