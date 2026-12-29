---
id: TASK-005
title: Codex 接上同一條路徑（S2）
status: done
depends_on: [TASK-011]
---

# TASK-005 Codex 接上同一條路徑（S2）

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E3、E4、E5](README.md#驗收條件)

## 起點與交付

[TASK-004](TASK-004-claude.md)。在 S1 已跑通的路徑上加入 Codex，題目同為 `polyglot-c-py`。交付 `backends/codex.py` 與 `init --harness codex`，沿用 S1 的 live 入口、store 與報告。不修改其他家模組。

## 實作範圍

- 登入前先以本機假模型服務驅動真實 Codex，比照 `tests/integration/test_codex_workspace_access_native.py`，在 Docker 預設 seccomp 的題目容器內跑兩模式：能執行 shell、寫入題目目錄、Dry argv 沒有 Drydock 加的 sandbox 參數、非 git 目錄不被拒。amd64 模擬下若失敗，Codex × Terminal-Bench 在 Apple Silicon 主機標為受阻並記錄原因。
- 依 [Codex 以容器為邊界](SYSTEM_DESIGN.md#harbor-如何啟動兩種模式)，兩模式共用 `sandbox_mode = "danger-full-access"`、`approval_policy = "never"`、`web_search = "disabled"`。Native 執行 `codex exec --skip-git-repo-check --json` 並解析 JSONL，Dry 不帶 `--worktree`。
- 交付 `init --harness codex`，由使用者觸發，可先於 TASK-011 進行：建立 Host 的 `~/.drydock-eval/codex/`，在 Host 以暫時的 `CODEX_HOME` 執行一般瀏覽器登入 `codex login`，並固定 `cli_auth_credentials_store = "file"`。只保存 `auth.json`，刪除暫時目錄，不讀取或改動 `~/.codex`，之後顯示登入狀態。不使用 `--device-auth`：它需要在帳號啟用裝置代碼登入，而裝置代碼可能被釣魚；瀏覽器登入的結果只送回本機 `localhost:1455`。[官方文件](https://learn.chatgpt.com/docs/auth) 提供登入後把 `auth.json` 複製進容器的做法。`init --harness codex --check` 以新容器執行 `codex login status`：0.179.0 把結果寫在 stderr，只有 `Logged in using ChatGPT` 算通過，API Key 登入視為失敗，且不顯示原始輸出。
- 每個模式結束後把更新過的 `auth.json` 寫回 Host，兩模式依序執行，不同時使用同一份登入。[官方文件](https://learn.chatgpt.com/docs/auth/ci-cd-auth) 要求保存更新後的檔案，且不得由多個工作同時使用。
- 在 `check_mode` 以 `codex app-server` 讀兩模式實際生效的 sandbox、設定層與 `web_search`，先記錄 0.179.0 的實際回傳再寫檢查。
- Codex 的 `allowed_hosts` 為 `auth.openai.com`、`chatgpt.com`，取自官方原始碼的 [manager.rs](https://github.com/openai/codex/blob/main/codex-rs/login/src/auth/manager.rs) 與 [model-provider-info](https://github.com/openai/codex/blob/main/codex-rs/model-provider-info/src/lib.rs)，官方文件沒有 CLI 專用清單。以真實配對確認，並確認撤銷評測登入的方式。檢查用的容器實測需要以 `SSL_CERT_FILE` 指向 Runtime 內的 CA 憑證，否則連線失敗；題目容器也可能沒有 CA 憑證，兩模式都要確認，Dry 另需確認 Drydock 會保留這個變數。

## 驗收

在 `evaluation/` 預覽選題可用 `uv run --locked python -m drydock_eval plan --campaign preview --suite terminal-bench-2.1 --task polyglot-c-py --harness codex`。

- 離線測登入目錄不存在、sandbox 不是 full access、載入題目 `.codex/` 設定層、`web_search` 未關閉。輸入已含 cached，驗證不重加。只接受新單輪 session 的累計值，無法確認時標缺值。
- 經使用者授權後跑 `polyglot-c-py` 真實一對，證據要求同 S1，報告新增 Codex 一列。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked pytest -q tests/unit/test_codex.py
```

## Review 後驗證紀錄

- 2026-12-27 真實配對 `codex-first`（`polyglot-c-py`、`gpt-6.3-astra`、CLI 0.179.0，僅供流程驗證）：兩個不同容器，Task 與 Runtime digest 相同，兩模式 reward 1，Native 44.24 秒，Dry 49.16 秒。CLI 沒有回報實際模型，報告只列要求的模型。
- 2026-12-28 斷網、假登入，在 arm64 Runtime 由真實 Drydock 與 Codex 啟動，取得實際參數與工作目錄後以 `codex app-server` 的 `config/read` 讀取生效設定。兩模式皆為 `danger-full-access`、`never`、`web_search=disabled`。題目目錄放入會改變這三項的 `.codex/config.toml`：Native 有看到但標為停用，Dry 從自己的私有目錄啟動，沒有看到。
- 這項檢查以一次性方式完成，沒有加進每次執行的流程：設定由固定範本產生，CLI 版本固定，派工前已比對。升級 Codex 版本時重做。
- 2026-12-28 登入更新與寫回，以 `codex app-server` 的 `account/read`（`refreshToken: true`）觸發，不呼叫模型，走正式的打包、清理與寫回程式：
  - 先以假登入與容器內的假更新伺服器測試，確認真實 Codex 寫出的檔案欄位不變，兩模式皆寫回成功。
  - 再以真實登入依序更新 Native 與 Dry：兩次都換發新的 refresh token 並寫回 Host，權限維持 `0600`，沒有暫存檔殘留。Dry 使用 Native 寫回後的登入再次更新成功，新的 access token 可查詢用量。
  - 這項測試使用獨立容器，沒有經過 Harbor 的網路白名單。更新所用的 `auth.openai.com` 已在白名單內。
