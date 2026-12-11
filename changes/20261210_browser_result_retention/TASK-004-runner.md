---
id: TASK-004
title: Runner、CLI 與 MCP 整合
status: done
depends_on: [TASK-002, TASK-003]
---

## 實作範圍

在成功進入 BrowserRound 後排程單次 task；管理 root 對應的 task、停止旗標與在途批次。CLI dispatch 的 finally 與 MCP 既有 shutdown 接入相同停止操作，不把掃描放進 worker 名額或 worker deadline。

[低階設計與任務依賴](LLD.md)

## 驗收

- [x] 一般派工、準備失敗與單純啟動 server 均無掃描。成功的 start/resume 會觸發；同 root 的重疊呼叫不堆積 task。
- [x] 用同步事件暫停背景批次，觀察 MCP 已回傳本輪結果；CLI 收尾停止新批次，釋放目前的 I/O 後即可取得 EOF 與退出碼。
- [x] 取消與重複 shutdown 皆能結束，不會在執行緒仍使用 fd 時解鎖。清理發生例外時 stdout、stderr、工具通知與 worker 結果沒有額外訊息。

## 驗收紀錄

| 驗收項目 | 驗證方式與結果 |
| --- | --- |
| 觸發條件、非 worker 名額與同 root 合併 | `tests/integration/test_browser_retention_runner.py` 驗證單純啟動 MCP server lifespan、一般派工與 `BrowserRound` 準備失敗（`browser_runtime_unavailable`）均不排程掃描；成功的 browser `start`/`resume` 觸發 `schedule(browser_root)` 且不占 `_active`，同 root 重疊呼叫合併為單一 task。 |
| MCP 正常回傳續掃、CLI 收尾與 stop 期間 SIGTERM（143） | 目前由 `tests/integration/test_browser_retention_acceptance.py` 以同步事件暫停背景批次，驗證 MCP 工具呼叫在掃描暫停時已回傳結果並於 `Runner.shutdown()` 時安全收尾；CLI 子程序於 `dispatch` 的 `finally` 通知停止新批次、等待當批完成後回傳 JSON／EOF／退出碼 0，並驗證在 `Runner.run` 中與 `stop_retention()` 期間收到 `SIGTERM` 皆先等當批與 `session.close()` 完成後再傳遞 cancellation 並以 `143`（`128 + SIGTERM`）結束。 |
| 內外部取消分離、重複 shutdown 與靜默 | 同一測試檔驗證 `RetentionCoordinator` 重用 `execution._await_cleanup`（AnyIO shield），內部 task 取消不影響未取消的 `stop()` 呼叫端、外部取消 `stop()` 會在當批與 `close()` 結束後才傳遞 `CancelledError`，執行緒使用 fd 期間絕不提前解鎖，重複 `stop()` 冪等；清理拋出例外時 `Runner`、CLI 與 MCP 的 stdout、stderr、工具通知與 `TaskResult` 皆無額外訊息。 |

初版驗收執行 `.venv/bin/pytest -v tests/integration/test_browser_retention_runner.py`（7 passed）、`.venv/bin/pytest -q tests/unit/test_runner.py tests/integration/test_cli.py tests/integration/test_mcp.py`（55 passed）與 `.venv/bin/pre-commit run --files src/drydock_agents/core/browser/retention.py src/drydock_agents/core/runner.py src/drydock_agents/interfaces/cli.py tests/integration/test_browser_retention_runner.py changes/20261210_browser_result_retention/TASK-004-runner.md`（`ruff check`、`ruff format`、`ty` 全數通過）。全程僅於暫存目錄執行，未觸碰真實 `~/.drydock-agents` 資料。
