---
id: TASK-003
title: 逐輪授權、預檢與回報
status: done
depends_on: [TASK-001]
---

## 實作範圍

在 agy 的共同 start/resume 路徑接入唯讀預檢，設定 DRY_WORKER_WEB，更新 permissions 摘要、診斷與舊警告。

[低階設計](LLD.md)

## 驗收

- [x] 父環境帶入 1 但本輪省略 web 時，命令明確覆寫為 0；反向亦成立。驗證 resume 採用本輪值。
- [x] 舊 profile 缺 hook、規則遭停用或未驗證版本，web=false 時均在送出任務前失敗。檢查診斷與修復方式。web=true 可在舊 profile 依原生政策執行。
- [x] 驗證 URL 與 MCP deny 合併、使用者原生 deny 及 context_filter；核對 web_search 欄位與警告。確認派工全程不改寫 hook。

## 驗收紀錄

- 2026-12-11（macOS / Python 3.14.8，全使用暫存 profile）：
  - `.venv/bin/pytest tests/unit/test_agy.py tests/unit/test_agy_web_hooks.py tests/unit/test_harness_support.py tests/unit/test_browser_adapter_policy.py tests/unit/test_runner.py tests/integration/test_agy_worker.py tests/integration/test_agy_web_hook_init.py tests/integration/test_worker_profiles.py` -> **209 passed**。
  - `.venv/bin/pytest tests/unit/test_agy.py tests/unit/test_agy_web_hooks.py tests/integration/test_agy_worker.py tests/integration/test_agy_web_hook_dispatch.py` -> **54 passed**（涵蓋父環境 `DRY_WORKER_WEB=1/0` 雙向覆寫與 CLI/MCP start/resume、缺檔/缺群組/停用/衝突/損壞 JSON/未驗證版本與非 macOS 平台在原生權限查詢與任務交付前失敗、`web=true` 舊 profile 與未驗證版本 fallback、URL/MCP/使用者原生 deny 合併與 `context_filter=partial`、`web_search=deny_by_hook|native`、移除舊 `search_web` 警告並保留 `tool_permission_denied`/`sandbox_error`、派工全程不改寫 `hooks.json` 且不建立寫入鎖）。
  - `.venv/bin/pre-commit run --files ...` -> 全部通過（`ruff check`、`ruff format`、`ty`、`python tests naming` 等）。
  - host 以 agy 1.5.28 跑過 opt-in 原生 worker I/O、browser policy 與 workspace scope replacement 三個案例，皆通過。
  - 模擬 agy 的 fixtures 可指定平台，在任意 CI 主機上執行已驗證 macOS 的成功路徑及未驗證 Linux 的阻擋路徑。
