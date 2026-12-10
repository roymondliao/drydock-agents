---
id: TASK-005
title: 填報指引與整體驗收
status: done
depends_on: [TASK-004]
---

## 目標與實作範圍

更新 `plugins/drydock-agents/skills/dry-worker/SKILL.md`、`reference/cli.md` 與 `reference/mcp.md`（後兩者位於該 skill 目錄）。說明 main agent 如何填報及補充一個具體使用問題。[系統設計](SYSTEM_DESIGN.md#架構與責任) · [驗收矩陣](LLD.md#驗收矩陣)

- 提供可實際執行的建立與追加範例，包括尚無 session 的填法、欄位錯誤重送，以及拿 MCP 收據從 CLI 追加。區分報告 ID 與原生 session ID。
- 說明使用本機證據位置與必要摘要，原始 log 的生命週期由來源管理。若成功回覆遺失，先核對本機報告，避免直接重送產生重複紀錄。
- 對照 README 的待討論項目；文件中區分已提供的操作與待確認的提醒時機；記載已確認的保存政策。

## 驗收

- [x] 用測試帳號及合成資料核對兩份 reference 的範例與工具名稱、頂層欄位、回覆格式和結束碼；確認原有派工指引仍可使用。
- [x] 逐列核對 LLD 驗收矩陣，各情境可對應到前四項任務的測試。
- [x] 執行 `uv run pytest -q` 與 `uv run pre-commit run --all-files`，記錄通過、略過及未驗證項目。

## 驗收紀錄

| 驗收情境 | 驗證方式 |
| --- | --- |
| 四題格式、Unicode、多欄錯誤、尚無 session 的證據、跨月追加、撞名與不安全路徑 | `tests/unit/test_issue_logs.py` 核對驗證結果、Markdown 位元組、收據與磁碟內容。 |
| 並行與中斷 | `tests/integration/test_issue_log_entries.py` 在獨立程序同步追加，並在原子取代前中斷寫入，再次開啟原報告追加。 |
| CLI 與 MCP 互通、錯誤與補正 | 同一整合測試檔透過 CLI subprocess 和 stdio MCP 從兩個方向建立後追加，比對收據、完整錯誤及寫入結果。 |
| 工具發現、既有派工、填報手冊 | `test_mcp.py` 核對工具清單和既有 Tasks 協商；`test_mcp_skills.py` 核對 skill。另在暫存帳號實際執行兩份手冊的建立、追加、補正重送及 MCP 收據轉 CLI 範例。 |

全庫 pytest 有 686 項通過、28 項略過，通報功能的 55 項測試全部通過。略過項目需要另外啟用原生 harness、主機瀏覽器或安裝 wheel 的環境，本次未驗證這些環境。全庫 pre-commit 檢查通過。
