---
id: TASK-001
title: 私有儲存與輪次標記
status: done
depends_on: []
---

## 實作範圍

在 core/browser/retention.py 建立 LLD 的 v1 格式與相對路徑操作。固定鎖檔和可 replace 的狀態檔分開。實作新版輪次標記的發布順序、UTC 時間讀寫、非阻塞鎖與資源釋放。供 002 的寫入方與 003 的讀取方共用。

[低階設計與任務依賴](LLD.md)

## 驗收

- [x] 在臨時 profile 中往返讀寫合法狀態，驗證檔案權限與 UUID。舊格式、損壞或不相符的標記不會成為刪除候選。
- [x] 兩個程序競爭同一把鎖，驗證只有一方成功，持鎖者被終止後可再次取鎖。
- [x] 在 replace 之前中斷，讀取者只看到完整的前一版。驗證不跟隨被替換成連結的鎖或控制檔。

## 驗收紀錄

| 驗收項目 | 驗證方式與結果 |
| --- | --- |
| 合法 v1 狀態往返、權限、UUID、UTC 時間與非候選標記 | `tests/unit/test_browser_retention_storage.py` 在 `tmp_path` 暫存 profile 驗證 `.retention/`、`deleting/`、`results/`、`drydock-browser-<uuid>/`、`attempt-N/`（`0700`）與 `scan.lock`、`scan.json`、`last-error.json`、`round.lock`、`round.json`、`process.json`（`0600`）往返、固定鎖 inode、`publish_round` 以 exclusive `mkdir` 建目錄（拒絕接管舊目錄）→ 鎖 → 原子發布 `round.json`、`mark_finished` 冪等、`reload_state` 讀到無效或錯誤資料後禁止再次 mark、重用 `files.py` flags；舊格式／無鎖／無標記／版本不符／損壞 JSON／UUID 不相符／雙時間戳矛盾均不成為刪除候選且不補鎖。 |
| 雙程序競爭鎖、SIGKILL 後重新取鎖與不可繼承 fd | `tests/integration/test_browser_retention_locks.py` 以獨立子程序競爭 `scan.lock` 與 `round.lock`，確認僅一方成功、另一方非阻塞返回 `None`，持鎖者遭 `SIGKILL` 後可立即取回同一固定 inode 的鎖；另驗證 `close_fds=False` 派生子程序仍不繼承鎖 fd（`O_CLOEXEC`）。 |
| replace 前中斷、符號連結與 fd／鎖收尾防護 | `tests/integration/test_browser_retention_locks.py` 於 `os.replace` 前對寫入子程序送出 `SIGKILL`，確認 `scan.json`、`round.json`、`process.json` 保留完整前一版，初始發布中斷則維持無標記非候選；`tests/unit/test_browser_retention_storage.py` 驗證 `open_locked_round` 略過 symlink 與非目錄項目、被替換成連結的鎖與控制檔一律以 `ELOOP` 拒絕且不觸碰目標，並驗證失敗與忙碌路徑不重複 `close` fd、inode 變更（`ESTALE`）時不按舊名稱誤 `unlink` 新 inode。 |

執行 `.venv/bin/pytest -v tests/unit/test_browser_retention_storage.py tests/integration/test_browser_retention_locks.py`（22 passed）與 `.venv/bin/pre-commit run --files src/drydock_agents/core/browser/retention.py tests/unit/test_browser_retention_storage.py tests/integration/test_browser_retention_locks.py changes/20261210_browser_result_retention/TASK-001-storage.md`（`ruff check`、`ruff format`、`ty` 與檔案檢查全數通過）。全程使用暫存目錄，未觸碰真實 `~/.drydock-agents` 資料。
