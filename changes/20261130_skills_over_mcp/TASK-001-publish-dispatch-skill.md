---
id: TASK-001
title: "透過本機 MCP server 發布 dry-worker 派工 skill"
status: implemented
scope: skills-over-mcp
---

# TASK 001 透過 MCP 載入派工指引

## Goal

使用者只安裝 Drydock 並在支援的 Claude Code 註冊本機 MCP server，即可在新對話中發現派工 skill、載入指引並取得 worker 回覆。原生 plugin 和 MCP 共用同一份內容。

## Design references

[系統設計與流程圖](../../docs/System-Design.md#claude-code-如何經-mcp-載入派工-skill) · [本任務 LLD](./LLD.md)

## Implementation

- [x] 將既有 skill 及兩份 reference 隨 sdist 和 wheel 發布。從安裝資源建立固定的 FastMCP skill catalog，接入現有 STDIO server。
- [x] 加入已安裝 wheel 的協定測試與既有派工相容性回歸。
- [x] 更新使用指南，說明 server 註冊、skill 呼叫方式、適用環境及 plugin 路徑。於本 change 的 ACCEPTANCE.md 分列安裝產物、STDIO 與原生 host 證據。

## Files

主要變更位置為 pyproject.toml、src/drydock_agents/interfaces/mcp_server.py、tests/integration/ 與 README.md。skill 的維護入口沿用 [plugin 內的 SKILL.md](../../plugins/drydock-agents/skills/dry-worker/SKILL.md)。

## Validation

Review 獨立重跑已安裝 wheel 的 Skills、MCP 與 resume 測試，共 31 項通過。Claude Code 互動驗收停在連線前，測試 profile 未登入且無法解析 Anthropic 服務位址；派工與主對話交付仍待驗。[驗收紀錄與重跑方式](./ACCEPTANCE.md)

已知問題：Git 已忽略 `.DS_Store`。若本機 skill 目錄已有此檔，editable 啟動仍會因額外檔案失敗，從該目錄建置的 wheel 也會帶入該檔。

## Acceptance criteria

- [x] 從 sdist 建出的 wheel，在 repo 外安裝並啟動後可列出 dry-worker，讀取三份檔案且內容與維護來源一致。
- [x] 單純發現或讀取 skill 不觸發設定與派工。既有 client 仍可使用原工具、Tasks 及原本的能力不足診斷。
- [ ] 乾淨、支援 MCP skills 的 Claude Code 互動 session 在沒有本機派工 plugin 的條件下，經 MCP 發現、載入 skill 並完成一次可歸因的 worker 派工。
