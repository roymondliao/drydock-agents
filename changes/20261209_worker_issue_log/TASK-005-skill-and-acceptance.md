---
id: TASK-005
title: 填報指引與整體驗收
status: todo
depends_on: [TASK-004]
---

## 目標與實作範圍

更新 `plugins/drydock-agents/skills/dry-worker/SKILL.md`、`reference/cli.md` 與 `reference/mcp.md`（後兩者位於該 skill 目錄）。說明 main agent 如何填報及補充一個具體使用問題。[系統設計](SYSTEM_DESIGN.md#架構與責任) · [驗收矩陣](LLD.md#驗收矩陣)

- 提供可實際執行的建立與追加範例，包括尚無 session 的填法、欄位錯誤重送，以及拿 MCP 收據從 CLI 追加。區分報告 ID 與原生 session ID。
- 說明使用本機證據位置與必要摘要，原始 log 的生命週期由來源管理。若成功回覆遺失，先核對本機報告，避免直接重送產生重複紀錄。
- 對照 README 的待討論項目；文件中區分已提供的操作與待確認的提醒時機；記載已確認的保存政策。

## 驗收

- [ ] 用測試帳號及合成資料核對兩份 reference 的範例與工具名稱、頂層欄位、回覆格式和結束碼；確認原有派工指引仍可使用。
- [ ] 逐列核對 LLD 驗收矩陣，各情境可對應到前四項任務的測試。
- [ ] 執行 `uv run pytest -q` 與 `uv run pre-commit run --all-files`，記錄通過、略過及未驗證項目。
