---
id: TASK-005
title: 整合公開入口並驗收三家逐輪權限
status: completed
depends_on: [TASK-001, TASK-002, TASK-003, TASK-004]
---

## 目標

從公開 CLI 與 MCP 以相同契約完成逐輪 worktree 派工，記錄可重跑的原生證據。[LLD](LLD.md)

## 實作

- 在 CLI `start`、`resume` 將新增的目錄與測試選項組成 Core 物件。從相同模型發布 MCP 工具 schema，維持 Tasks 受理、取消與回傳流程。
- 更新 dispatch skill、CLI/MCP 參考及測試指南。示範明確授權 worktree、暫存及 runtime 目錄，向 worker 指明實際測試 cwd。
- 沿用現有 fixture、STDIO Tasks 與原生 worker 驗收入口。用可寫探針和最小測試觀察 native argv、settings、工具 cwd、`TMPDIR`、測試退出碼和外部目錄實際權限。在此 change 的 `ACCEPTANCE.md` 記錄版本、重跑方式與受阻組合。

## 驗收條件

- [x] CLI 與 MCP fixture 對相同輸入產生等價的原生 argv、欄位診斷和受理行為，並完成 CLI → MCP 及 MCP → CLI 的續接。
- [x] 三家 backend 各有兩個 repo、目錄縮小、省略授權及原生拒絕的驗收證據，並核對 profile 設定。[ACCEPTANCE](ACCEPTANCE.md)
- [x] 實際測試結果有指令、cwd 與退出碼。只有 worker 回覆、驗證環境受限或工作中斷時，紀錄對應的未驗狀態。
