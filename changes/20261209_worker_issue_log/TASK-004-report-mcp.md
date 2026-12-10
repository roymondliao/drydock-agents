---
id: TASK-004
title: MCP 工具與跨入口整合
status: todo
depends_on: [TASK-003]
---

## 目標與實作範圍

在 `src/drydock_agents/interfaces/mcp_server.py` 公開 `report_issue`、`add_issue_update`。此任務接在 CLI 完成後，以真實協定一次驗收兩個方向的互通。[回傳與錯誤](LLD.md#回傳與錯誤) · [跨入口驗收案例](README.md#跨入口驗收案例)

- 工具 schema 公開頂層具名欄位並保留省略語意，由 core 統一驗證。兩個工具以一般前景呼叫工作，阻塞的儲存操作放在線程執行。
- 成功收據與錯誤物件放在 structuredContent，操作失敗時設 isError。更新 `tests/integration/test_mcp.py` 的既有工具清單斷言，保留 start／resume 的 Tasks 協商檢查。

## 驗收

- [ ] 經 stdio MCP 的 tools/list 核對 schema，tools/call 驗證無 Tasks 協商仍可建立與追加。
- [ ] 在 `tests/integration/test_issue_log_entries.py` 測 MCP 建立 → CLI 追加與反向操作；收據、原始四題及補充時間均正確。
- [ ] 同一個多欄無效請求從兩端送出，檢查欄位錯誤集合相同、MCP 工具失敗旗標正確，且無寫入副作用。
- [ ] 執行 `uv run pytest -q tests/integration/test_mcp.py tests/integration/test_issue_log_entries.py`。
