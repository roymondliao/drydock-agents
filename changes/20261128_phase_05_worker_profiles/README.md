---
id: FEATURE-20261128-PHASE-05-WORKER-PROFILES
title: "Phase 5｜一次設定 worker profile，從 CLI 與 MCP 派工"
status: implemented
created: 2026-11-28
depends_on: [FEATURE-20261126-PHASE-02-SESSION-CONTINUATION]
related_features: [FEATURE-20261126-PHASE-04-HOST-BACKEND-DISPATCH]
scope:
  - claude-worker-profile
  - codex-worker-profile
  - agy-worker-profile
  - init-and-enabled-backends
---

# Phase 5｜一次設定 worker profile，從 CLI 與 MCP 派工

## 需求目標

使用者在同一台機器上為要用的 backend 設定一次 dry-mode 專用 profile。之後 main agent 可以從 CLI 或 MCP 派工、跨入口追問。使用者日常新增的全域指令、hooks、skills 或 plugins 應與 worker 隔離。Phase 1–4 的現況見[本機檢驗紀錄](../../docs/Historical-Verification-Notes.md)。

## 文件與閱讀順序

| 文件 | 責任 | 狀態 |
| --- | --- | --- |
| [README](./README.md) | 需求、任務與整體驗收 | implemented |
| [System Design](./DESIGN.md) | Profile、workspace 與原生 harness 的責任 | draft |
| [LLD](./LLD.md) | 路徑、原生呼叫、診斷與驗證 | draft |
| `TASK-*.md` | 各任務的實作與驗收 | 見下表 |
| [ACCEPTANCE](./ACCEPTANCE.md) | 本次驗收、重跑命令與未實測項目 | recorded |

## 功能需求

1. 共用 runner 依作業系統使用者與 backend 選取固定的 `~/.drydock-agents/{claude,codex,agy}/`。各 backend 分別初始化，可跨 repo 重用。
2. 首次設定由使用者在對應環境使用原生 CLI 登入並選擇 worker 預設。CLI 與 MCP 共用這份設定。認證有效期間可直接派工；失效時回傳可操作的原生重新授權指引。MCP host 的服務註冊仍由 host 管理。
3. 每個 `start` 有獨立的工作目錄。`resume` 帶回原 backend、session ID 與 workspace，只送追問。模型、effort 與權限的原生基準來自專用 profile，明確指定的逐輪選項仍由 adapter 處理。
4. 使用 CLI `dry-worker init` 以鍵盤多選設定或停用 worker，保存時只增減選中的項目。CLI 與 MCP 共用 `~/.drydock-agents/config.toml` 的啟用清單，程序可用 `DRY_WORKER_BACKENDS` 覆寫當次派工。

## 設計決策與實作任務

| Task | 交付範圍 | 前置依賴 | 狀態 |
| --- | --- | --- | --- |
| [TASK-001](./TASK-001-claude-profile.md) | 共用路徑與 Claude Code 首個跨入口流程 | Phase 2 續接、Claude adapter | implemented |
| [TASK-002](./TASK-002-codex-profile.md) | Codex 專用設定與原生 thread | TASK-001、Phase 4 Codex adapter | implemented |
| [TASK-003](./TASK-003-agy-profile.md) | agy 專用 HOME 與原生 conversation | TASK-001、Phase 4 agy adapter | implemented |
| [TASK-004](./TASK-004-init-and-enabled-backends.md) | CLI 初始化、MCP env 與共用啟用清單 | TASK-001、TASK-002、TASK-003 | implemented |
| [TASK-005](./TASK-005-worker-model-and-effort-defaults.md) | init 與共用 config 的逐 backend 模型、推理強度偏好 | TASK-004 | implemented |

## 驗收條件

- [ ] 三個 backend 分別完成一次原生設定。CLI 與 STDIO MCP 從不同 cwd 啟動後仍找到同一份 backend profile，跨入口取得同一原生對話的回答。
- [x] 同一 backend 的兩個新任務有不同的 workspace 與 session ID；追問重用各自的原目錄與對話。
- [ ] 在日常 profile 放入可辨識的測試指令或 hook。先驗證對照組確實載入，再證明 worker 的有效上下文或工具事件排除了該項目。逐 backend 記錄內建工具、workspace 設定與管理政策的觀察。
- [ ] model／effort 各自採用本輪明確值、Drydock 偏好、原生預設。逐輪覆寫後仍能回到預設。已配置的 worker deny、原生 sandbox 與外層 host 限制仍有效。
- [x] 缺少設定、認證失效或 profile 無法存取時，兩個入口回報原因及下一步。背景派工不開登入頁、不改用日常 profile。
- [x] CLI 初始化後兩個入口共用啟用清單；MCP env 可單獨選擇 backend。停用後首輪與續接均在 worker 啟動前拒絕。[TASK-004 驗收情境](./TASK-004-init-and-enabled-backends.md#acceptance-criteria)

## Delivery evidence

專用 profile 與子程序環境已接上共用 Runner。CLI／MCP fixture 已驗證跨入口與循環；Claude、Codex 的 loopback 跨入口與 agy 原生離線驗收見 [ACCEPTANCE](./ACCEPTANCE.md)。[使用者設定](../../docs/Worker-Profiles.md)
