---
id: TASK-002
title: 加入逐輪請求與結果契約
status: pending
---

## 加入逐輪請求與結果契約

前置任務：—。[設計細節](LLD.md)

## 工作內容

把 README 的同一筆登入測試派工分別送進 CLI 和 MCP，以 fixture 驗證兩個入口生成同一個 Core 請求。模型與序列化由本 task 交付；真實測試執行由 TASK-005 接入。

[System Design](SYSTEM_DESIGN.md#派工流程) · [LLD](LLD.md#輸入與輸出) · [既有程式入口](../../src/drydock_agents/core/schemas.py) · [test_argv 契約](LLD.md#test_argv-契約)

## 驗收條件

- [ ] 測試含空白的單一參數、空字串參數和字面星號，逐項比較輸入與 Core 收到的 argv。
- [ ] 分別省略 worktree、傳空陣列、整條命令字串、非字串元素、只有空白的執行檔名稱或 NUL。核對兩個入口指向同一錯誤欄位；MCP 的 browser 欄位也要拒絕字串型別的布林值。
- [ ] 用既有測試比對普通派工、普通 test_argv 的文字與 JSON。對合法 browser 請求驗證未接入 runner 時回不可用；以結果 fixture 驗證已進入本輪但未觸發測試時為 not_run 和空 attempts。
