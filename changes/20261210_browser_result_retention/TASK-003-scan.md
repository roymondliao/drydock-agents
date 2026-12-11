---
id: TASK-003
title: 分批掃描、到期判定與恢復
status: done
depends_on: [TASK-001]
---

## 實作範圍

實作掃描鎖、兩個時間門檻、按 UUID 的輪次判定與可恢復刪除。遍歷堆疊與停止旗標跨批保留。以合成磁碟資料測試，可在 002 之外獨立開發。

[低階設計與任務依賴](LLD.md)

## 驗收

- [x] 用注入時鐘驗證 168 小時、14 天的邊界，首次觀察時間在重跑時維持原值。掃描紀錄損壞或位於未來時重新掃描。
- [x] 鎖被持有、群組仍在或無法查詢、舊格式、外部連結及掛載邊界均按 LLD 處理；確認不列舉 harness 目錄。
- [x] 在 rename 後、刪除途中及完成時間提交前停止，重跑能續刪，取消不會提前更新掃描時間。驗證單項失敗和整體列舉失敗的不同處理。

## 驗收紀錄

| 驗收項目 | 驗證方式與結果 |
| --- | --- |
| 168 小時、14 天邊界、首次觀察時間與失效／未來掃描紀錄 | `tests/unit/test_browser_retention_scan.py` 以注入 UTC 時鐘驗證 `604799`/`604800` 秒掃描門檻、`1209599`/`1209600` 秒保留門檻與未來輪次時間戳保留；驗證異常輪次首次觀察寫入 `abandoned_observed_at` 並清理配對通道，7 天後重跑維持原觀察時間，滿 14 天後刪除；另驗證損壞與未來 `scan.json` 皆觸發重掃。 |
| 鎖占用、群組狀態、舊格式、連結、掛載與 harness 隔離 | 同一測試檔驗證 `scan.lock` 與 `round.lock` 持鎖時略過、`starting`／缺 `process.json`／存活或無法查詢群組皆保留、`running` 且確認 `ESRCH` 視為停止、舊格式／孤兒通道／未知項目保留且不補鎖、待刪樹內符號連結只 `unlink` 不傷外部目標、跨掛載子目錄保留並記錄 `EXDEV`，以及各 harness 目錄設為 `0000` 不可讀時掃描仍完成且不列舉。 |
| 分批遍歷、中斷續刪、取消不提前提交與單項／整體失敗 | 同一測試檔以小批量（`batch_size=2/3/4`）驗證在原子 `rename` 到 `.retention/deleting/<uuid>/` 後、刪除途中（即使 `round.json` 已移除）與單調時鐘預算耗盡提交前停止時均不更新 `scan.json`，重跑可自待刪區優先續刪並於完整列舉後才提交；另驗證單項錯誤（`EEXIST`、通道清理失敗、跨 mount）記錄 `.retention/last-error.json` 後仍繼續並提交完成時間，而整體列舉失敗（`results/` 異常或根目錄 `scandir` 失敗）則保留原完成時間。 |

執行 `.venv/bin/pytest -v tests/unit/test_browser_retention_scan.py tests/unit/test_browser_retention_storage.py tests/integration/test_browser_retention_locks.py`（29 passed）與 `.venv/bin/pre-commit run --files src/drydock_agents/core/browser/retention.py tests/unit/test_browser_retention_scan.py changes/20261210_browser_result_retention/TASK-003-scan.md`（`ruff check`、`ruff format`、`ty` 全數通過）。全程僅於 `tmp_path` 暫存 profile 執行刪除與測試，未觸碰真實 `~/.drydock-agents` 資料。
