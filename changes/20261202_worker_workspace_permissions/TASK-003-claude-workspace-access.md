---
id: TASK-003
title: 接上 Claude Code 目錄、Edit 與測試指令
status: completed
depends_on: [TASK-001]
---

## 目標

在 Claude Code 的首輪與續接以原生參數提供明確範圍的檔案編輯與測試指令授權。[LLD](LLD.md#claude-code)

## 實作

- 在 adapter 追加本輪 `--add-dir` 和絕對 worktree 的 `Edit` 規則，保留私有目錄的 `Edit(/**)`、safe mode 及原生 deny 行為。
- 從 `test_argv` 產生單一測試指令的 `Bash` allow。原生測試驗證 `cd` 與測試命令的個別匹配，並確定帶空格的路徑與 quoting。無法表達成精確規則時回欄位診斷。
- 保留 JSON 結構化答覆及 `permission_denials`。檢查 shell 的可寫暫存位置和實際工作目錄。

## 驗收條件

- [x] `Edit` 和 `Write` 能操作授權 worktree。無測試指令選項時使用 profile 原生 Bash 規則。
- [x] 指定測試可在 worktree 執行至退出，其他指令與相鄰目錄依原生規則拒絕或要求核准。續接可縮小或省略該輪授權。
