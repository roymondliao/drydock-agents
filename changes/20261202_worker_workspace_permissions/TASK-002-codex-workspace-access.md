---
id: TASK-002
title: 接上 Codex 寫入範圍及續接替換
status: planned
depends_on: [TASK-001]
---

## 目標

用 Codex 原生 CLI 表達當輪的 worktree 及暫存權限，驗證續接可縮小寫入範圍。[LLD](LLD.md#codex)

## 實作

- 先以本機 Codex 跑同一 session 的 A → B → 省略授權探針。核對 `exec resume` 的參數位置、`-c sandbox_workspace_write.writable_roots` replacement，以及原生 baseline 在 `read-only` 和 `workspace-write` 下的恢復方式。
- 實作通過原生驗證的 argv 接線，沿用既有 dry config、MCP 查詢、output schema 檔及取消流程。先證明 scope 可安全替換再啟用。無法替換的版本回具體診斷。
- 依實際 shell 環境驗證 `TMPDIR`。沿用結構化 native events 與 warnings 回報 denied operation。

## 驗收條件

- [ ] 首輪 Codex 能寫入授權 worktree 與暫存目錄。續接至 B 時 A 不再因上輪設定可寫，省略設定時回到原生基準，session 仍相同。
- [ ] 模擬 managed 或 host 拒絕時保留原生原因。無 workspace grant 的普通派工、原生 schema、模型偏好和 Web 選項已有回歸證據。
