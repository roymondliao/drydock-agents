---
id: TASK-002
title: 加入逐輪請求與結果契約
status: completed
---

## 加入逐輪請求與結果契約

前置任務：—。[設計細節](LLD.md)

> 本頁保留原版本的交付與驗收紀錄。Host runner 遷移依 [TASK-007](TASK-007-host-runtime.md) 與 [TASK-008](TASK-008-host-acceptance.md) 執行。

## 工作內容

把 README 的同一筆登入測試派工分別送進 CLI 和 MCP，以 fixture 驗證兩個入口生成同一個 Core 請求。模型與序列化由本 task 交付；真實測試執行由 TASK-005 接入。

[System Design](SYSTEM_DESIGN.md#派工流程) · [LLD](LLD.md#輸入與輸出) · [既有程式入口](../../src/drydock_agents/core/schemas.py) · [test_argv 契約](LLD.md#test_argv-契約)

## 驗收條件

- [x] CLI 和 MCP 的 start／resume 逐項傳入含空白、空字串與字面星號的 argv，Core 收到的完整請求一致。
- [x] 缺 worktree 或 test_argv、null、空陣列、整條命令字串、非字串元素、空白執行檔名稱和 NUL 均回相同的錯誤欄位。MCP 拒絕字串型別的 browser。
- [x] 普通派工及 scoped test_argv 保留文字、JSON 和原生請求行為。合法 browser 請求在 runtime 接入前回 `browser_runtime_unavailable`，序列化 `not_run` 與空 attempts。測試結果 fixture 另核對 attempt 退出碼與外層退出碼可獨立表示。[驗收紀錄](ACCEPTANCE.md#task-002) · [CLI／MCP fixture](../../tests/integration/test_browser_contract.py) · [Core 結果 fixture](../../tests/unit/test_worker_contract.py)
