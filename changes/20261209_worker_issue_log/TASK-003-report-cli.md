---
id: TASK-003
title: CLI 建立與追加入口
status: done
depends_on: [TASK-002]
---

## 目標與實作範圍

在 `src/drydock_agents/interfaces/cli.py` 註冊 `dry-worker report-issue` 與 `dry-worker report-issue add`。兩者從 stdin 接受 UTF-8 JSON，分別呼叫 core 的建立與追加操作。[模組與操作](LLD.md#模組與操作) · [回傳與錯誤](LLD.md#回傳與錯誤)

- 群組 callback 只在沒有子命令時處理建立，確保 add 只讀取一次 stdin。操作獨立於 Runner 與 backend 設定。
- 成功時 stdout 輸出 report_id 與絕對 path，結束碼 0。輸入解析與驗證錯誤回傳結束碼 2，找不到報告及儲存錯誤回傳 1；保留共用錯誤物件的完整 fields。

## 驗收

- [x] 在 `tests/integration/test_issue_log_entries.py` 經 CLI subprocess 建立後追加，核對 JSON 收據、同一檔案與內容；測試不使用真實帳號資料。
- [x] 測無效 UTF-8、損壞 JSON、多欄錯誤、合法 ID 但原檔不存在，以及補正重送。沒有原生 worker 時仍可填報。
- [x] 執行 `uv run pytest -q tests/integration/test_issue_log_entries.py tests/integration/test_cli.py`。
