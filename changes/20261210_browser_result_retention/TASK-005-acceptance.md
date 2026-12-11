---
id: TASK-005
title: 跨入口與異常中止驗收
status: done
depends_on: [TASK-004]
---

## 實作範圍

使用臨時 profile、兩個 worktree 與獨立的 runner 程序跑外部入口。沿用 tests/integration/test_browser_runtime.py、test_browser_contract.py 和 CLI/MCP fixtures；注入控制點取代真實等待 7 天或 14 天。

[低階設計與任務依賴](LLD.md)

## 驗收

- [x] 兩個 repo 同時透過 CLI/MCP 啟用 browser，只有一方掃描；驗證普通 worker 名額和結果不受影響。
- [x] 終止 runner 並讓受管群組繼續寫檔，掃描保留結果。群組消失後只記首次觀察，滿 14 天才刪除。
- [x] 比較未到期、刪除成功與失敗的 CLI 輸出、EOF、退出碼及 MCP 回應；測試 MCP shutdown、CLI 取消與下次呼叫重試。
- [x] 紀錄實際執行的測試命令與結果，涵蓋現有瀏覽器契約、原生通道與 runner 測試。以大量小檔案驗證批次預算和取消點，記錄單次在途 I/O 對 CLI 收尾的影響。

## 驗收紀錄

| 驗收項目 | 驗證方式與結果 |
| --- | --- |
| 雙 worktree 跨程序 CLI + 真實 stdio MCP 競鎖與名額隔離 | `tests/integration/test_browser_retention_acceptance.py::test_two_worktrees_concurrent_cli_and_stdio_mcp_only_one_scans_and_worker_quota_unaffected` 以共享暫存 profile、獨立 `repo-a`（stdio MCP，`max_workers=1`）與 `repo-b`（獨立 CLI）驗證：MCP 掃描在 batch 2 持鎖暫停時，本輪 browser `tools/call` 已回傳結果且同 server 一般派工不受名額影響；CLI 競鎖記錄 `outcome=lock_busy` 並正常結束；放行後 MCP 記錄 `outcome=completed`、移除到期輪次並提交 `scan.json`，無額外通知。 |
| 強殺 runner、重導輸出群組存活、首次觀察與 14 天到期 | `tests/integration/test_browser_retention_acceptance.py::test_sigkill_runner_with_live_redirected_group_preserves_then_observes_and_expires_after_14d` 以 `SIGKILL` 終止 CLI runner，確認 `stdin/stdout/stderr` 重導至 `/dev/null` 的同群組子程序仍持續寫入 `artifacts/live.log`；`T1` 掃描（`completed`、`scan_ts=T1`）保留結果與通道；群組結束後 `T2` 首次觀察清除通道並寫入 `abandoned_observed_at=T2`（`scan_ts=T2`），`T3=T2+7d` 維持原觀察時間（`scan_ts=T3`），`T4=T2+14d` 刪除結果（`scan_ts=T4`）。 |
| 靜默輸出、MCP shutdown／CLI SIGTERM 持鎖中斷與重試 | `tests/integration/test_browser_retention_acceptance.py::test_silence_across_not_due_deleted_and_failed_plus_mcp_shutdown_and_cli_cancel_retry` 比較刪除成功（`completed`）、未到期（`not_due`）與刪除失敗（`completed` 且寫入 `.retention/last-error.json`）的 CLI JSON stdout／空 stderr／退出碼 0 與 MCP 回應完全一致；並於 batch 2 持鎖且已有部分進度時分別測 MCP EOF shutdown 與 CLI `SIGTERM`（以事件迴圈 `SIGTERM` barrier 確認收到訊號且資源收尾完成後退出 `143`），兩者均記錄 `outcome=stopped` 且不提前更新 `scan.json`，後續呼叫重試完成清理並提交 `scan.json`。 |
| 大量小檔批次預算、取消點與 CLI 收尾實測 | `tests/integration/test_browser_retention_acceptance.py::test_large_small_files_batch_budget_cancellation_and_cli_shutdown_measurement` 以 500 個小檔（10 子目錄 × 50 檔）驗證 `SCAN_BATCH_SIZE=32` 於 3 批後取消時 `entries_processed <= 96`、進度安全停留在 `.retention/deleting/<uuid>/` 且續跑可完整移除（`batches_run > 10`）；另以 barrier 確保 CLI 收尾時有在途批次執行，本機實測 CLI 自 worker 完成至退出 EOF 耗時 **62.2 ms**（`outcome=stopped`, `batches=2`, `entries=32`；未設脆性 CI 時間上限）。 |

目前 runner 的故障注入測試保留排程合併、例外與重複取消。CLI 收尾、SIGTERM 和 MCP 回傳由本檔所列端對端案例覆蓋。

### 初版實際執行命令與結果

| 命令 | 結果 |
| --- | --- |
| `.venv/bin/pytest -v -s tests/integration/test_browser_retention_acceptance.py` | **4 passed**（25.95s） |
| `.venv/bin/pytest -q tests/unit/test_browser_retention_storage.py tests/unit/test_browser_retention_scan.py tests/integration/test_browser_retention_locks.py tests/integration/test_browser_retention_round.py tests/integration/test_browser_retention_runner.py tests/integration/test_browser_retention_acceptance.py` | **48 passed**（34.28s） |
| `.venv/bin/pytest -q tests/integration/test_browser_contract.py tests/integration/test_browser_runtime.py tests/integration/test_browser_native_channels.py tests/unit/test_browser_adapter_policy.py tests/unit/test_runner.py` | **116 passed, 3 skipped**（61.47s） |
| `.venv/bin/pytest -q tests/integration/test_browser_native_channels.py tests/integration/test_browser_native_policy.py tests/integration/test_browser_host_acceptance.py` | **10 skipped**（0.07s，見下方 opt-in 侷限） |
| `DRY_WORKER_TEST_BROWSER_NATIVE=codex,claude,agy .venv/bin/python -m pytest -q tests/integration/test_browser_native_channels.py` | **3 passed**（三家原生通道） |
| `DRY_WORKER_TEST_BROWSER_NATIVE=codex,claude,agy .venv/bin/python -m pytest -q tests/integration/test_browser_native_policy.py` | **3 passed**（原生 profile 與 resume） |
| `.venv/bin/pre-commit run --files tests/integration/test_browser_retention_acceptance.py changes/20261210_browser_result_retention/TASK-005-acceptance.md` | **全數通過**（`ruff check`、`ruff format`、`ty`、檔案檢查） |

### Opt-in 與環境侷限

- 本次所有測試均使用 `tmp_path` 與 repo 內 `TemporaryDirectory` 暫存 profile，未觸碰真實 `~/.drydock-agents` 資料。
- 以下 10 項原生／主機瀏覽器整合測試預設為 opt-in。另行啟用的執行結果列於上表。
  - `tests/integration/test_browser_native_channels.py`（3 項）與 `tests/integration/test_browser_native_policy.py`（3 項）：需另行設定 `DRY_WORKER_TEST_BROWSER_NATIVE=codex,claude,agy` 並具對應原生 harness。
  - `tests/integration/test_browser_host_acceptance.py`（4 項）：需另行設定 `DRY_WORKER_TEST_HOST_BROWSER=1`（Playwright + 本機 Chromium），以及選擇性 `DRY_WORKER_TEST_BROWSER_NATIVE` 與 `DRY_WORKER_TEST_WHEEL_VENV`。
- 單次 CLI 收尾須等待已提交給執行緒池的當批同步 I/O 返回（至多 `32` 項目，無法搶占已進入核心的系統呼叫），因此本機實測結果僅供量測參考，不對極慢或遠端檔案系統承諾硬性退出時限。
