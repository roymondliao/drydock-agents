---
id: TASK-005
title: Codex 接上同一條路徑（S2）
status: todo
depends_on: [TASK-004]
---

# TASK-005 Codex 接上同一條路徑（S2）

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E3、E4、E5](README.md#驗收條件)

## 起點與交付

[TASK-004](TASK-004-claude.md)。在 S1 已跑通的路徑上加入 Codex，題目同為 `polyglot-c-py`。交付 `backends/codex.py` 與 `init --harness codex`，沿用 S1 的 live 入口、store 與報告。不修改其他家模組。

## 實作範圍

- 登入前先以本機假模型服務驅動真實 Codex，比照 `tests/integration/test_codex_workspace_access_native.py`，在 Docker 預設 seccomp 的題目容器內跑兩模式：能執行 shell、寫入題目目錄、Dry argv 沒有 Drydock 加的 sandbox 參數、非 git 目錄不被拒。amd64 模擬下若失敗，Codex × Terminal-Bench 在 Apple Silicon 主機標為受阻並記錄原因。
- 依 [Codex 以容器為邊界](SYSTEM_DESIGN.md#harbor-如何啟動兩種模式)，兩模式共用 `sandbox_mode = "danger-full-access"`、`approval_policy = "never"`、`web_search = "disabled"`。Native 執行 `codex exec --skip-git-repo-check --json` 並解析 JSONL，Dry 不帶 `--worktree`。
- 交付 `init --harness codex`，由使用者觸發：建立 `~/.drydock-eval/codex/`，以一次性容器執行 `codex login --device-auth` 產生評測專用 `auth.json`，登入後顯示登入狀態。`init --harness codex --check` 以新容器顯示登入狀態，使用者確認登入類型為 ChatGPT 訂閱。程式只以唯讀來源提供，更新只在 tmpfs。不得假設 Harbor 上傳到 `/tmp` 已符合要求。
- 在 `check_mode` 以 `codex app-server` 讀兩模式實際生效的 sandbox、設定層與 `web_search`，先記錄 0.179.0 的實際回傳再寫檢查。
- 實測並固定 Codex 的 `allowed_hosts` 與 CA 處理，確認撤銷評測登入的方式。

## 驗收

- 離線測登入目錄不存在、sandbox 不是 full access、載入題目 `.codex/` 設定層、`web_search` 未關閉。輸入已含 cached，驗證不重加。只接受新單輪 session 的累計值，無法確認時標缺值。
- 經使用者授權後跑 `polyglot-c-py` 真實一對，證據要求同 S1，報告新增 Codex 一列。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked pytest -q tests/unit/test_codex.py
```
