---
id: TASK-002
title: 本機報告建立與原子追加
status: done
depends_on: [TASK-001]
---

## 目標與實作範圍

在 `core/issue_logs.py` 完成 `create_report(payload)` 與 `add_report_update(payload)`，串起 TASK-001 的驗證、Markdown 與本機儲存。[儲存與並行](LLD.md#儲存與並行)

- 驗證成功後才存取 `profiles.profile_root()/bug-reports`。依 LLD 的 UTC 月目錄集中實作定位；收到舊 ID 時以建檔時間找原檔。報告保留至使用者手動刪除。
- 以穩定目錄的跨程序鎖保護建立和追加。建立時撞名重選 ID 並更新標題；追加時在鎖內讀取舊內容，保留舊位元組後再接上補充。兩者均透過私有暫存檔完整發布，成功後傳回相同格式的收據。
- 按 LLD 區分找不到與儲存錯誤，檢查擁有者、目錄／檔案類型與權限，拒絕連結與路徑逃逸。證據位置只作文字保存。

## 驗收

- [x] 用臨時帳號根目錄測同秒撞名、跨月追加、權限、符號連結、缺檔及 I/O 失敗；無效輸入不建立目錄，發布前失敗保留原內容。
- [x] 在 `tests/integration/test_issue_log_entries.py` 以兩個獨立程序同步追加，確認兩筆各出現一次。中斷發布前的寫入者後，原報告完整且下一個程序可取得鎖。
- [x] 執行 `uv run pytest -q tests/unit/test_issue_logs.py tests/integration/test_issue_log_entries.py`。
