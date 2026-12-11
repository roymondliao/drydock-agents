---
id: TASK-002
title: 在 dry-worker init 安裝 hook
status: done
depends_on: [TASK-001]
---

## 實作範圍

串接 initialize_backend()，在選好 agy profile 後、詢問原生登入前安裝。依 LLD 實作私有檔案、並行互斥、原子發布、衝突與診斷。

[低階設計](LLD.md)

## 驗收

- [x] 新舊 profile 均可在 skip login 時安裝。重跑一致設定時不寫檔；既有其他群組、登入與對話資料保持完整。
- [x] 兩個 init 同時執行只產生一個受管群組。模擬外部編輯、發布前失敗、同名衝突及損壞 JSON，驗證不覆蓋已偵測的變更。
- [x] 只選其他 backend、停用 worker 或未選 agy 時不安裝；安裝失敗時不保存本次待啟用的 backend 清單。

## 驗收紀錄

| 驗收項目 | 驗證方式與結果 |
| --- | --- |
| 新舊 profile、skip login、重跑不寫檔與既有資料保留 | `tests/unit/test_agy_web_hooks.py` 與 `tests/integration/test_agy_web_hook_init.py` 驗證新 profile 建立 `0600` `hooks.json`、舊 profile 保留登入／對話與其他群組原順序並追加受管群組；重跑一致設定保持內容、inode 與 mtime；CLI `init` 選 `agy` 並 skip login 成功安裝，登入取消時保留已裝 hook 且不寫入 `config.toml`。 |
| 並行互斥、外部編輯、發布前失敗、衝突與損壞 JSON | `tests/integration/test_agy_web_hook_init.py` 以兩個獨立子程序同步呼叫 `install_web_hook`（以 barrier 同步起跑），確認只產生一個受管群組且無殘留暫存檔；`tests/unit/test_agy_web_hooks.py` 模擬初次建檔前外部檔出現（排他 `os.link` 拒絕）、更新前外部編輯（重查 inode／內容不一致放棄）、`os.replace` 失敗、同名衝突（含 `enabled=false`）與損壞 JSON，確認皆回傳 `configuration_invalid`、清除暫存檔且不覆蓋原檔或回顯原檔內容。 |
| 非 agy／停用不安裝與失敗不保存啟用清單 | `tests/integration/test_agy_web_hook_init.py` 重用 `run_init` 驗證只選 `codex` 或停用 worker 皆不建立 agy `hooks.json`；agy `hooks.json` 衝突時 `init` 以退出碼 `2` 回報 `[configuration_invalid]`，保留原 `hooks.json` 且不寫入本次待啟用的 `config.toml`。 |

執行 `.venv/bin/pytest -v tests/unit/test_agy_web_hooks.py tests/integration/test_agy_web_hook_init.py`（21 passed）、`.venv/bin/pytest -q tests/integration/test_worker_profiles.py -k "test_init_agy or test_init_cancel"`（2 passed）與 `.venv/bin/pre-commit run --files src/drydock_agents/adapters/agy/hooks.py src/drydock_agents/core/initialization.py tests/unit/test_agy_web_hooks.py tests/integration/test_agy_web_hook_init.py changes/20261211_agy_web_tool_hooks/TASK-002-init-install.md`（全數通過）。全程僅使用暫存 profile，未碰真實 `~/.drydock-agents`。
