---
id: TASK-002
title: "用 uv 驗證 plugin 發行檔並建立 GitHub Release"
status: implemented
depends_on: [TASK-001]
scope: github-actions
---

# TASK 002 用 uv 執行發行檢查與 GitHub Release

## Goal

讓 PR 的 plugin 同步檢查與合併後的發版使用 Drydock 鎖定的環境。發版產物是指向已驗證 commit 的版本 tag 和 GitHub Release。

## Design references

- Samsara 參考版本為 `2366fcaf72b354183697e132b3ea36dcce982e08`。[CI](https://github.com/roymondliao/samsara/blob/2366fcaf72b354183697e132b3ea36dcce982e08/.github/workflows/ci.yml) · [Release](https://github.com/roymondliao/samsara/blob/2366fcaf72b354183697e132b3ea36dcce982e08/.github/workflows/release.yml)
- [Drydock 現有 workflow](../../.github/workflows/plugin-distribution.yml) · [發行檔同步程式](../../scripts/sync_plugin_distribution.py) · [TASK-001](./TASK-001-github-plugin-install-and-update.md)

## Implementation

1. 更新 `.github/workflows/plugin-distribution.yml`。保留現有 PR／push 檢查與唯讀權限。用 `.python-version` 選 Python、固定相容的 uv 版本，依 `uv.lock` 同步環境，再以 `uv run` 執行同步、追蹤狀態檢查及 Git diff 檢查。錯誤訊息提供可本機重跑的 uv 命令。
2. 新增 `.github/workflows/release.yml`。參考 Samsara 的 merged PR 與手動觸發流程，每次 PR 合併至 main 都比對專案版本，版本變更才發版。自動發版使用合併進 main 的 commit，手動發版限定 main。只有發版 job 取得 `contents: write`。
3. 發版前以相同 uv 環境驗證發行檔與版本來源，記錄 tag 的命名規則及其來源。採用 Drydock 現有版本與同步邏輯，不引用 Samsara 專用 CLI。版本未變的一般合併不得意外建立新 release。
4. 檢查遠端 tag 指向的 commit 與既有 GitHub Release。首次發版建立 annotated tag 與帶自動產生說明的 Release；同 commit 重跑可略過已完成步驟；已有正確 tag 但缺 Release 時可補建。遇到 tag 指向不同 commit 或遠端查詢失敗時停止，不移動既有 tag。

## Validation

以乾淨 checkout 驗證成功路徑，再以過期或未追蹤的發行檔驗證 CI 確實失敗。檢查 workflow 語法、觸發條件與權限。以暫存 Git remote 和替身驗證發版首次執行、重跑、部分成功後恢復及 tag 衝突。實作驗收不建立正式 tag，也不發布正式 Release。

## Acceptance criteria

- [x] 兩份 workflow 都在 uv 管理的專案環境執行，CI 會辨識發行檔漂移並提供修正命令。
- [x] 未合併便關閉的 PR 不會發版。每次發版的 tag 和 Release 可追溯到同一個已驗證 commit。
- [x] 首次發版、重跑、缺 Release、tag 衝突均有可重跑的驗證紀錄。清楚標記本機模擬與實際 GitHub Actions 執行結果。

## Out of scope

PyPI 上傳、公開 plugin 商店上架及變更 CLI／MCP 派工行為。

## Implementation record

兩份 workflow 使用 uv 0.12.0、repo 的 `.python-version` 與 `uv sync --locked`。發版 tag 為 `v<pyproject.toml 的 project.version>`，三家 plugin 版本須相符。合併 PR 會先比對 base 版本，手動執行可補發 main 上選定 revision 的缺漏產物。

隔離 checkout 以 Python 3.14.8 完成鎖定環境安裝、重新產生、追蹤檢查與乾淨 diff。修改來源 skill 後產生差異，將發行檔移出暫存 Git index 後追蹤檢查失敗。以 `uv run pytest -q tests/integration/test_release.py` 驗證版本不變略過、API 查詢失敗、annotated tag 指向、Release 建立中斷後補建、重跑與異 commit tag 衝突。兩份 YAML 已解析並核對事件條件與權限。實際 GitHub Actions runner、GitHub token 權限及正式 Release 待線上驗收。
