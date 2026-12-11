---
id: TASK-001
title: 套件規則與唯讀比對
status: done
depends_on: []
---

## 實作範圍

在 agy adapter 放入 hooks.json，從套件資源載入單一受管群組。建立供 init 與派工共用的嚴格比對及唯讀驗證操作，為 Web hook 建立獨立的已驗證版本與平台判定。

[低階設計](LLD.md)

## 驗收

- [x] 對五個完整工具名稱、一般工具及相似前後綴驗證 matcher。執行資源中真正的 handler，核對 1、0、缺值及非法值的 JSON 與退出碼。
- [x] 用臨時 profile 測缺檔、無效 JSON、重複鍵、同名變更、停用、符號連結與其他群組。唯讀操作不改動原檔。
- [x] 覆蓋 macOS / 1.5.28 及未驗證的版本或平台，確認 browser 與 workspace access 的既有能力判定未受影響。

## 驗收紀錄

| 驗收項目 | 驗證方式與結果 |
| --- | --- |
| 套件資源、matcher 與真實 handler 執行 | `tests/unit/test_agy_web_hooks.py` 自 `importlib.resources` 載入 `adapters/agy/hooks.json` 的單一群組 `drydock-web-tools-v1`，驗證 matcher 只匹配五個完整工具名稱（排除一般工具、MCP 與相似前後綴），並透過 `/bin/sh -c` 執行真實 handler，核對 `DRY_WORKER_WEB` 為 `1`、`0`、缺值、空字串與非法值皆退出碼 `0` 並輸出預期 JSON。 |
| 臨時 profile 嚴格比對與唯讀驗證 | `tests/unit/test_agy_web_hooks.py` 在 `tmp_path` 暫存 profile 測試缺檔、只有其他群組、合法群組（含重排鍵與不同空白及其他群組）、無效 JSON、非物件、`NaN`、頂層／巢狀重複鍵、停用（`enabled=false`）、型別不符（`enabled=1`）、內容變更，以及符號連結／硬連結／FIFO／跨 mount，確認唯讀操作不建立目錄且不改動原檔內容、inode 與 mtime，診斷亦不回顯原檔內容。 |
| 獨立版本／平台能力判定 | `tests/unit/test_agy_web_hooks.py` 與 `tests/unit/test_harness_support.py` 驗證 `web_hooks` 僅接受 `darwin` / `1.5.28`，拒絕未驗證版本（含 `1.5.27`/`1.5.29`/`1.5.28-rc1`）與非 macOS 平台，且 `browser` 與 `workspace_access` 既有能力判定與 `FEATURES` 完全未受影響。 |

執行 `.venv/bin/pytest -v tests/unit/test_agy_web_hooks.py tests/unit/test_harness_support.py`（48 passed）與 `.venv/bin/pre-commit run --files src/drydock_agents/adapters/agy/hooks.json src/drydock_agents/adapters/agy/hooks.py src/drydock_agents/adapters/support.toml src/drydock_agents/core/harness_support.py tests/unit/test_agy_web_hooks.py changes/20261211_agy_web_tool_hooks/TASK-001-hook-contract.md`（全數通過）。全程僅使用 `tmp_path` 暫存 profile，未碰真實 `~/.drydock-agents`。
