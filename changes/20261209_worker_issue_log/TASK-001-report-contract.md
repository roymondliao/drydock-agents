---
id: TASK-001
title: 通報資料契約與 Markdown
status: done
depends_on: []
---

## 目標與實作範圍

建立 `src/drydock_agents/core/issue_logs.py` 的共用請求、收據、錯誤型別及純文字渲染函式，讓兩個入口使用一致的欄位定義。此任務可在沒有檔案系統或 worker 的環境下驗收。[資料契約](LLD.md#資料契約) · [檔名與 Markdown](LLD.md#檔名與-markdown)

- 建立須填四題；追加須有合法 report_id 且至少填一題。依原始鍵集合區分省略、空白與 null。第四題驗證 backend、原生 session ID 與 reference；尚未取得 session 時接受明確的 null 及說明。
- 彙整頂層、巢狀欄位及獨立條件錯誤，回傳路徑與穩定原因。驗證 report_id 的完整格式與日期時間。錯誤訊息避免回顯原始輸入。
- 建立時按固定順序渲染四題；補充只渲染有提供的題目，保留題號、UTC 補充時間、多行與 Unicode 內容。

## 驗收

- [x] 在 `tests/unit/test_issue_logs.py` 比對建立與追加的 Markdown 全文，包括空行、帶標題的輸入與多行證據。
- [x] 分別驗證缺 session_id、合法 UUID、null 加說明、null 未附說明、未知鍵、型別錯誤及空追加。一份含多處錯誤的輸入須傳回完整的欄位集合。
- [x] 執行 `uv run pytest -q tests/unit/test_issue_logs.py`。
