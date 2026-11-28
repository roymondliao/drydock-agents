---
id: FEATURE-20261126-PHASE-04-HOST-BACKEND-DISPATCH
title: "Phase 4｜在不同 host 派工給可用的 backend"
status: blocked
created: 2026-11-26
depends_on: [FEATURE-20261126-PHASE-02-SESSION-CONTINUATION]
related_features: [FEATURE-20261126-PHASE-01-ISOLATED-RESPONSE]
scope:
  - codex-worker
  - agy-worker
  - host-plugins
---

# Phase 4｜在不同 host 派工給可用的 backend

## 需求目標

讓 Claude Code、Codex 與 agy host 安裝共用派工 skill。加入 Codex 與 agy worker adapters，讓 main agent 可以選擇 Claude Code、Codex 或 agy worker，透過同一組操作取得回覆與續接。[Plugin 發行方式](../../docs/Dry-Mode-Worker.md#在-main-agent-安裝派工-skill)

## 文件與閱讀順序

| 文件 | 責任 | 狀態 |
| --- | --- | --- |
| [README](./README.md) | 需求、範圍、整體驗收與 task 相依關係 | blocked |
| [System Design](./DESIGN.md) | 系統邊界與元件責任 | draft |
| [LLD](./LLD.md) | 介面、執行流程與驗證契約 | draft |
| `TASK-*.md` | 各項實作、檔案範圍與驗收 | 見 task |
| [ACCEPTANCE](./ACCEPTANCE.md) | 本次實測、重跑命令與阻擋 | recorded |

## 功能需求

新增 Codex 與 agy worker adapters，沿用 Phase 1 的 discovery、runner 與結果格式，以及 Phase 2 的 CLI／MCP 續接契約。三個 main-agent host 透過原生 plugin 取得同一份派工 skill，各依 host 支援的入口派工並收取回覆。agy 的 session 級 dry 與 web 邊界見 [LLD](./LLD.md#agy-worker)。

## 設計決策與實作任務

| Task | 交付範圍 | 前置依賴 | 狀態 |
| --- | --- | --- | --- |
| [TASK-001](./TASK-001-codex-worker.md) | 接入 Codex worker | Phase 2 | completed |
| [TASK-002](./TASK-002-host-plugins.md) | 從各 host 安裝及派工 | Phase 2，可先用 Claude worker | blocked |
| [TASK-003](./TASK-003-agy-worker.md) | 接入 agy worker | Phase 2 | completed |

## 驗收條件

- [ ] 在有 shell 權限的 host 驗證純 CLI 路徑：安裝本機 plugin 指引，停用 dry-worker 的 MCP 連線，從新 session 透過 CLI 查詢 backend、派工並取回全文。另以未安裝 plugin 的環境直接執行已安裝的 CLI，確認命令可獨立使用。派工 skill 只載入 main-agent host。
- [ ] 逐 host 記錄安裝來源、host 版本、所選 backend、Tasks 能力，以及 start／resume 的實際入口和結果。遇到 `-32021` 時確認本輪尚未啟動；允許改走背景 CLI 時，保留原操作與續接資訊。
- [x] Claude、Codex 各能從非 Git workspace 完成 start 與 resume。兩輪使用相同的原生 ID 與 cwd，追問能使用前文。覆蓋跨入口及至少一組 host 與 worker 不同的組合。
- [x] 對每個 backend 核對實際工具、檔案與網路邊界、有效模型與 effort，以及設定錯誤、session 失效與程序中斷。記錄 host、CLI 版本、安裝方式與各路徑結果。

## 選用實驗：Skills over MCP

三個 host 的原生 plugin 與純 CLI 路徑各自驗收。另行評估各 host 能否從 MCP 發現、讀取並實際採用同一份派工 skill，結果逐 host 記錄。[實驗方法與發行判準](./LLD.md#選用實驗skills-over-mcp)

## Delivery evidence

Codex、agy adapters 與三種原生 plugin 已實作。Claude 與 Codex host 的實際兩輪已通過。直接本機 agy worker 的 start 和 resume 已通過。agy host 啟動巢狀 agy 遭原生沙箱拒絕讀取 profile，MCP 路徑仍受既有 deny 拒絕。詳見 [本次驗收](./ACCEPTANCE.md)。
