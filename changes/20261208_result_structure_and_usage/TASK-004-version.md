---
id: TASK-004
title: 版本升到 0.6.0
status: todo
depends_on: [TASK-003]
---

## 目標

結果的形狀是不相容的變更，版本從 0.5.1 升到 0.6.0（FR-9）。

這是這個 branch 的最後一步，由 user 決定什麼時候做：

- [遮蔽機密的 request](../20261208_secret_redaction_handler/README.md) 也在這個 branch 處理。等它的 TASK 完成後再做這一項，整個 branch 只升一次版本。
- PR 合併到 `main` 時，release 的 workflow 發現版本改變就會建立 `v0.6.0` 的 tag 與 release。

## 要修改的檔案

| 檔案 | 修改 | 怎麼改 |
| --- | --- | --- |
| `pyproject.toml` | `version = "0.5.1"` 改成 `version = "0.6.0"` | 手動 |
| `plugins/drydock-agents/.claude-plugin/plugin.json` | `"version"` 改成 `"0.6.0"` | 由腳本同步 |
| `plugins/drydock-agents/.codex-plugin/plugin.json` | 同上 | 由腳本同步 |
| `.antigravity-plugin/plugin.json` | 同上 | 由腳本同步 |
| `uv.lock` | `name = "drydock-agents"` 下一行的 `version = "0.5.1"` 改成 `version = "0.6.0"` | 手動 |

## 實作

1. 修改 `pyproject.toml` 的版本。
2. 執行 `uv run --no-sync python scripts/release.py --sync-version`。它把專案的版本寫進三個 plugin 的 manifest。
3. 修改 `uv.lock` 的那一行。`uv.lock` 裡其他套件的雜湊值也可能含有 `0.5.1` 這串字，只改 `name = "drydock-agents"` 的下一行。

三個 manifest 不要手動改。腳本改出來的內容如果不只版本那一行，停下來回報。

## 驗收條件

- [ ] 本任務變更的檔案只有上表列出的 5 個，各一行。
- [ ] `uv run --no-sync python scripts/release.py` 印出 `v0.6.0`，結束碼是 0。三個 manifest 的版本和專案不一致時，它會失敗。
- [ ] `uv lock --check --offline` 通過。
- [ ] `uv run pytest -q` 通過，沒有失敗。
- [ ] 不要 commit，不要執行 pre-commit，不要執行 git 指令；回報變更檔案清單與測試結果，交給 review（見 [README 的流程](README.md#流程)）。

整個 feature 交付前，review 依 [LLD 16.7](LLD.md#167-驗證) 核對三個 backend 的 start 與 Claude、Codex 的 resume 結果，記錄各範圍與同輪原生數字的對照。

review 時另外執行 `uv run --no-sync python scripts/sync_plugin_distribution.py --check`（CI 會跑這一項；它會讀 git 的檔案清單，所以不交給實作者）。
