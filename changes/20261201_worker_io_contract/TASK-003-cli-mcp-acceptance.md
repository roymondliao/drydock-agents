---
id: TASK-003
title: CLI 與 MCP 入口整合及端到端驗收
status: implemented
depends_on: [TASK-001, TASK-002]
---

## Goal

兩個入口都公開同一份任務、答案和診斷契約，保留現有 host 派工及續接方式。[LLD §2、§5](LLD.md)

## Implementation

- CLI 支援既有純文字 stdin 和顯式結構化輸入；MCP 工具保留 task 字串並增加選填欄位。兩端重用 Core 正規化與驗證。
- 更新派工 skill、CLI/MCP references、中英文 README 與測試指南，說明已驗證的答案、runner 診斷及由 main agent 發起的補答。
- 以相同 fixture worker 從兩個入口執行驗收矩陣，涵蓋 CLI → MCP 及反向續接、MCP Task 終態、格式無效與真正的執行失敗。新增本 change 的 ACCEPTANCE.md 記錄重跑方式、證據與限制。

## Acceptance criteria

- [x] CLI/MCP 對同一有效輸入及 worker 輸出交付一致的結構化答案與全文；缺相同欄位時回相同 Core code 和欄位。
- [x] 非法輸入不啟動 worker，純文字不誤判 JSON；CLI stdin/EOF、取消、timeout、required Tasks 拒絕及相同 binding 的追問均有回歸。
- [x] 答非所問但格式合法時不自動重送；main agent 明確 resume 才有第二次啟動。完整測試、lint、型別檢查及原生未驗項目可供 review。

CLI、MCP STDIO、skill 與操作文件已完成。公開入口的格式診斷、無效 binding 與憑證遮蔽已通過獨立複驗。[驗收紀錄](ACCEPTANCE.md#獨立-review-與修正)
