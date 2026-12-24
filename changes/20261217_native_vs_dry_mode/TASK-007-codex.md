---
id: TASK-007
title: Codex 專用登入與配對用量
status: blocked
depends_on: [TASK-006]
---

# TASK-007 Codex 專用登入與配對用量

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E3、E4、E5](README.md#驗收條件)

## 起點與交付

[TASK-006](TASK-006-claude.md)。交付 backends/codex.py。沿用 TASK-006 的 doctor、共用 Harbor 執行器與契約測試。Claude 可受阻。無須修改其他家模組。

## 實作範圍

- 交付該家 `init --harness codex` 的一次性 Login Container。只寫專用暫存 profile，驗證新容器可用後再啟用。用量與登入檢查分開。並行 refresh 未通過則限制同來源循序。
- 依 [Codex 以容器為邊界](SYSTEM_DESIGN.md#harbor-如何啟動兩種模式)，兩模式共用 `sandbox_mode = "danger-full-access"`、`approval_policy = "never"`、`web_search = "disabled"` 的設定。Native 執行 `codex exec --skip-git-repo-check --json` 並解析 JSONL。Dry 不帶 `--worktree`。對齊 codex exec 和 dry-worker 的模型、effort 與路徑說明。
- 依 [訂閱放行條件](LLD.md#訂閱放行條件)，由容器內 `dry-worker backends --json` 確認 `available` 與版本，Codex 略過 `workspace_access`，不另存版本清單。修改 `doctor.py` 的 `drydock_capability`，只對帶 `--worktree` 的家檢查 `workspace_access`。在 `check_mode` 以 `codex app-server` 讀兩模式實際生效的 sandbox、設定層與 `web_search`，先記錄 0.179.0 的實際回傳再寫檢查。
- 僅允許評測專用 auth.json 唯讀來源。驗證 ChatGPT 訂閱、私有 tmpfs 更新及下次登入。不得假設 Harbor 上傳到 /tmp 已符合要求。
- 實測並固定 Codex 在 Native 與 Dry 下必要的 `allowed_hosts`（模型 API、token 更新等），依 CLI 版本保存。驗證 allowlist 下兩模式都能完成登入檢查與單輪呼叫，並確認撤銷這次評測登入的方式。
- doctor --harness codex 與 run 共用 [訂閱放行條件](LLD.md#訂閱放行條件)。按模式記錄初次登入、更新、再次啟動與受阻原因。禁止以測試替身成功推定可登入。

## 驗收

- 測錯誤登入類型、失效來源、一般可寫層更新、任一模式 sandbox 不是 full access、載入題目 `.codex/` 設定層、`web_search` 未關閉。輸入已含 cached，驗證不重加。只允許新單輪 session 累計值，無法確認時標缺值。
- 離線測替身通過與受阻兩條路。無密鑰 Docker 另測同一執行路徑的假值隔離及回收。任何一側未通過則兩側均不發送模型請求，報告列原因。
- 登入前，比照 `tests/integration/test_codex_workspace_access_native.py` 以本機假模型服務驅動真實 Codex，在 Docker 預設 seccomp 的 amd64 與 arm64 題目容器內跑兩模式：能執行 shell 命令、寫入題目目錄，Dry argv 沒有 Drydock 加的 sandbox 參數，非 git 目錄不被拒。對照組開啟 sandbox 應失敗。amd64 模擬下若仍失敗，Codex × Terminal-Bench 在 Apple Silicon 主機標為受阻並記錄原因。
- 僅在正式驗證獲授權且每級檢查通過後，先跑固定 Terminal-Bench 一對，再以相同批次 resume 選 HumanEval 一對。保留兩模式相同 Task 與 Runtime digest、不同容器、實際模型、時間、用量或缺值原因、原題分數。無實測需標 E5 待驗。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked python -m unittest checks.check_codex
```
