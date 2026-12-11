---
id: TASK-002
title: 輪次與 attempt 的生命週期
status: done
depends_on: [TASK-001]
---

## 實作範圍

在 round.py 發布結果與同 UUID 通道，接入 001 的輪次鎖。host.py 在測試啟動與回收記錄狀態。保留現有 normal、timeout、取消和啟動失敗路徑；逐一確認程序、通道與鎖的收尾順序。

[低階設計與任務依賴](LLD.md)

## 驗收

- [x] 實際執行成功、失敗及同輪重試，確認既有 log_path、artifacts 和 launcher 行為，配對通道在收尾後消失。
- [x] 在 launch 前、launch 後記 PGID 前、running 與 reap 階段注入中斷，驗證落盤狀態不會把可能存活的群組記為停止。
- [x] 模擬維護資料寫入失敗與通道清理失敗，驗證既有 worker 回覆契約，且缺少確認的輪次不會取得 finished_at。

## 驗收紀錄

| 驗收項目 | 驗證方式與結果 |
| --- | --- |
| 成功、失敗、重試與收尾順序 | `tests/integration/test_browser_retention_round.py` 與既有 `tests/integration/test_browser_runtime.py` 驗證同輪失敗後重試通過、既有 `log_path`/`artifacts`/`launcher` 與 `normal`/`cancel`/`timeout`/`startup` 路徑、配對 `channel-<uuid>` 權限與收尾清除，以及「清通道 → 發布 `finished_at` → 釋放 `round.lock`」順序；另驗證未建立群組的啟動失敗可記錄 `stopped` 並正常收尾。 |
| 四階段中斷不誤記 `stopped` | `tests/integration/test_browser_retention_round.py` 在 launch 前、launch 後記 PGID 前（含呼叫端取消後 launch task 補記 `running`+PGID 再回收）、`running` 階段、`reap` 失敗與 `signal 0` 無法確認 `ESRCH` 時驗證落盤 `process.json` 保留 `starting`/`running(pgid)` 且不寫 `finished_at`。 |
| 維護資料與通道清理失敗契約 | `tests/integration/test_browser_retention_round.py` 模擬 `process.json` 寫入失敗、`mark_finished` 失敗與 `publish_round` 初始化失敗，確認不影響既有 worker 回應且缺確認輪次不寫 `finished_at`（必要 runtime I/O 失敗仍回 `browser_runtime_unavailable`）；模擬通道移除失敗確認設 `cleanup_error`、不寫 `finished_at` 並釋放 `round.lock`。 |

執行 `.venv/bin/pytest -v tests/integration/test_browser_retention_round.py tests/integration/test_browser_runtime.py`（19 passed）與 `.venv/bin/pre-commit run --files src/drydock_agents/core/browser/host.py src/drydock_agents/core/browser/round.py tests/integration/test_browser_retention_round.py changes/20261210_browser_result_retention/TASK-002-round.md`（`ruff check`、`ruff format`、`ty` 全數通過）。全程使用暫存目錄，未觸碰真實 `~/.drydock-agents` 資料。
