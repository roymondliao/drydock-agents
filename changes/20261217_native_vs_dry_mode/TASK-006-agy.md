---
id: TASK-006
title: agy 接上同一條路徑或記錄受阻（S3）
status: done
depends_on: [TASK-011]
---

# TASK-006 agy 接上同一條路徑或記錄受阻（S3）

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E3、E4、E5](README.md#驗收條件)

## 起點與交付

[TASK-004](TASK-004-claude.md)。在 S1 的路徑上加入 agy，題目同為 `polyglot-c-py`。交付 `backends/agy.py` 與 `init --harness agy`。與 TASK-005 互不依賴，Claude 和 Codex 的登入狀態不影響本案。

## 實作範圍

- 先在無題目 Linux 容器以 `agy login --no-browser` 實際登入，確認登入狀態能否以最小檔案保存、在新容器使用。[官方文件](https://antigravity.google/docs/cli/troubleshooting/) 提到可能依賴 OS keyring。2026-12-27 以假登入檔離線實測 1.6.3：官方文件沒有寫明檔案位置。以假的 Google 登入伺服器跑完整登入，容器沒有 keyring 時登入寫入容器內的 `/home/agent/.gemini/antigravity-cli/antigravity-oauth-token-unified`，以及同目錄的空檔 `antigravity-oauth-token-unified-session`。兩個檔案都要搬到新容器，缺少後者會被視為未登入；`antigravity-oauth-token` 是仍可讀取的舊檔名，1.6.3 登入時不會寫入。登入檔含 email，不得輸出內容。登入貼上授權碼後還要選方案。`agy login --status` 會連 `oauth2.googleapis.com` 驗證。若登入狀態無法搬到別的容器或只能用 API Key，本家標為受阻並記錄原因，不另找繞道。禁止匯出主機 keyring、保留登入容器或將登入狀態製成映像。更新後的登入檔依[寫回規則](SYSTEM_DESIGN.md#容器內的-profile)處理。
- 交付由使用者觸發的 `init --harness agy` 與 `init --harness agy --check`，可先於 TASK-011 進行。登入在容器的 tmpfs 進行，只把登入檔存回 Host 的 `~/.drydock-eval/agy/`；登入成功卻沒有產生這兩個檔案時，只列出新檔案的名稱並回報失敗，作為不可攜的證據。連續執行兩次 `--check` 都通過，才確認驗證時換發 token 不會讓 Host 的登入失效。trial 內複製到 tmpfs 的 profile。由容器內 `dry-worker backends --json` 確認 Drydock 支援 agy 的 workspace access。核對 [Web hook 預檢](../../src/drydock_agents/adapters/agy/adapter.py)、`agy -p` 和 Dry 的工具與路徑授權。
- agy 的 `allowed_hosts` 為 `oauth2.googleapis.com`、`daily-cloudcode-pa.googleapis.com`、`www.googleapis.com`。放行標準是[官方網路文件](https://antigravity.google/docs/business/networking/)有列出，且實測擋掉就無法執行。2026-12-28 以真實登入逐一擋掉測試 1.6.3：
  - `oauth2.googleapis.com`：擋掉後無法更新 token。
  - `daily-cloudcode-pa.googleapis.com`、`www.googleapis.com`：擋掉後回報 `Eligibility check failed` 並停止。`www.googleapis.com` 也提供上傳服務，放行會多一個可能的外洩管道，已由使用者同意。
  - `cloudcode-pa.googleapis.com`：官方文件有列出，但執行時沒有連線，擋掉也不影響，因此不放行。
  - 遙測用的 `play.googleapis.com` 不放行。
  - 測試擋網址時要模擬 Harbor 的行為，也就是接受連線後切斷。若只讓 DNS 查詢失敗，agy 會重試後照常執行，測不出問題。
- agy 更新 token 時會移除登入檔的 `tier_display_name`（方案顯示名稱），寫回檢查只允許這個欄位有無不同。
- 以真實配對確認，並確認撤銷評測登入的方式。登入容器實測需要以 `SSL_CERT_FILE` 指向 Runtime 內的 CA 憑證，否則連線失敗；題目容器也可能沒有 CA 憑證，兩模式都要確認，Dry 另需確認 Drydock 會保留這個變數。

## 驗收

在 `evaluation/` 預覽選題可用 `uv run --locked python -m drydock_eval plan --campaign preview --suite terminal-bench-2.1 --task polyglot-c-py --harness agy`。

- 離線測 keyring 不可攜、更新無法延續、缺 Web hook 及僅有 API Key 時阻擋。驗證 input 加 cache_read 的推定標記，保留 thinking 與 session 範圍未知原因。
- 經使用者授權後跑 `polyglot-c-py` 真實一對，證據要求同 S1；受阻時報告列出 agy 與受阻原因。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked pytest -q tests/unit/test_agy.py
```

## Review 後驗證紀錄

2026-12-28 真實配對 `agy-second`（`polyglot-c-py`、`gemini-helium-medium`、CLI 1.6.3，僅供流程驗證）：

- 兩個不同容器，Task 與 Runtime digest 相同，權限拒絕皆為 0，兩模式 reward 1，無殘留容器。Native 27.36 秒，Dry 45.57 秒。CLI 沒有回報實際模型，報告只列要求的模型。
- Native 期間更新的登入已寫回 Host，Dry 接著使用成功。
- 前一次 `agy-first` 失敗的原因是 `www.googleapis.com` 被擋，已修正。

撤銷登入的方式見 `evaluation/README.md` 的「評測結束後撤銷登入」。Google 端的移除步驟尚未實測，待評測結束後由使用者操作。
