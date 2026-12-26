---
id: TASK-006
title: agy 接上同一條路徑或記錄受阻（S3）
status: todo
depends_on: [TASK-004]
---

# TASK-006 agy 接上同一條路徑或記錄受阻（S3）

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E3、E4、E5](README.md#驗收條件)

## 起點與交付

[TASK-004](TASK-004-claude.md)。在 S1 的路徑上加入 agy，題目同為 `polyglot-c-py`。交付 `backends/agy.py` 與 `init --harness agy`。與 TASK-005 互不依賴，Claude 和 Codex 的登入狀態不影響本案。

## 實作範圍

- 先在無題目 Linux 容器以 `agy login --no-browser` 實際登入，確認登入狀態能否以最小檔案保存、在新容器唯讀使用。[官方文件](https://antigravity.google/docs/cli/troubleshooting/) 提到可能依賴 OS keyring；若登入狀態無法搬到別的容器或只能用 API Key，本家標為受阻並記錄原因，不另找繞道。禁止匯出主機 keyring、保留登入容器、將登入狀態製成映像或回寫來源。
- 可攜時交付由使用者觸發的 `init --harness agy` 與 `init --harness agy --check`，trial 內複製到 tmpfs 的 profile。由容器內 `dry-worker backends --json` 確認 Drydock 支援 agy 的 workspace access。核對 [Web hook 預檢](../../src/drydock_agents/adapters/agy/adapter.py)、`agy -p` 和 Dry 的工具與路徑授權。
- 實測並固定 agy 的 `allowed_hosts` 與 CA 處理，確認撤銷評測登入的方式。

## 驗收

- 離線測 keyring 不可攜、更新無法延續、缺 Web hook 及僅有 API Key 時阻擋。驗證 input 加 cache_read 的推定標記，保留 thinking 與 session 範圍未知原因。
- 經使用者授權後跑 `polyglot-c-py` 真實一對，證據要求同 S1；受阻時報告列出 agy 與受阻原因。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked pytest -q tests/unit/test_agy.py
```
