---
id: TASK-003
title: "接入 agy worker"
status: completed
phase: phase-04-host-backend-dispatch
depends_on: []
blocks: []
scope: agy-worker
---

# TASK 003 接入 agy worker

## Goal

在 v1 接入 Antigravity CLI，沿用共用 Runner、CLI 與 MCP Tasks，交回完整回答並可用原生對話續接。

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md#agy-worker)

## Implementation

1. 在既有 registry 註冊 agy，用單一 stdin NDJSON 事件傳入原文，解析 stdout 的完整 native result。Resume 先核對原生 init ID，再寫入 stdin。
2. 模型與 effort 逐輪選填。使用原生唯讀 `/permissions` 保留會被覆寫的 CLI 全域 deny，再加入當輪限制。`--web` 沿用有效原生權限。

## Files

- `src/drydock_agents/adapters/agy/`、`src/drydock_agents/adapters/models.toml`
- `src/drydock_agents/core/` 的共用程序輸入與設定檔生命週期
- `tests/unit/test_agy.py`、`tests/integration/test_agy_worker.py`

## Validation

以本機原生 agy 驗證 CLI 兩輪、目前原生 sandbox 的權限行為與錯誤。以 fixture 核對超過 64 KiB 的 init、取消與 CLI／MCP 共用入口。[本次驗收與重跑命令](./ACCEPTANCE.md#agy-worker)

## Acceptance criteria

- [x] 已登入的 agy 在非 Git workspace 完成 start／resume，保留原對話、全文與退出碼。
- [x] 覆蓋大型 init、未知 ID 零輸入、原生工具權限警告、失敗前的部分回答及取消。
- [x] 以 native 權限查詢驗證 deny 覆寫會取代清單，保留原有 CLI deny。以合成的 allow、ask、deny 驗證逐輪 web 選擇，記錄原生 sandbox、搜尋與上下文的限制。

## Out of scope

原生 host plugin 的載入及巢狀派工屬 [TASK-002](./TASK-002-host-plugins.md)。

## Implementation record

已實作 agy adapter，fixture 驗證 CLI 與標準 Tasks MCP 共用路徑。真實跨入口由 reviewer 獨立驗證。[驗收紀錄](./ACCEPTANCE.md#agy-worker)
