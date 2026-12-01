---
id: LLD-20261126-PHASE-03-RECOVERY-HANDOFF
title: "Phase 3｜並行任務、中斷與交接 Low Level Design"
status: draft
---

# Phase 3｜並行任務、中斷與交接 Low Level Design

## Contract status

本文件整理本階段的執行與驗收契約。[System Design](./DESIGN.md) · [需求與驗收](./README.md#驗收條件)

## Concurrent tasks and handoff

沿用 [Phase 2 續接介面](../20261126_phase_02_session_continuation/LLD.md#續接介面)。在同一 backend 先送出兩次 start，各有自己的 session 與 workspace。令 B 先於 A 完成，依各自的 CLI 背景程序或 MCP handle 收取結果。對 A 的追問使用 A 的 `backend`、`session_id`、`workspace`，B 亦同。每次 MCP resume 取得新的 `taskId`，該次的全文由標準 `tasks/get` 交付。工具與 web 授權依本輪請求決定。

交接只需要現有入口。Main agent 可將 B 回覆中的一項事實連同一個新問題交給 start。接手者在新的 cwd 取得新的原生 ID，B 的原檔案留在原目錄。是否提供檔案內容由 main agent 決定。

## Validation matrix

| 情境 | 驗收依據 |
| --- | --- |
| 並行派工 | 以不同限制區分 A、B。比對兩份全文、兩組續接資訊及各自的追問。讓 A 的 session 失效，A 收到 `session_unavailable`，B 的 resume 仍完成。 |
| Worker 異常退出，Runner 仍在 | Fixture 寫檔後以非零退出碼或訊號終止。核對本輪 failed 結果中的 `exit_code` 或 `exit_signal`、`error.message`、`error.remedy` 與可取得的輸出。CLI host 收取非零退出碼，MCP host 以該輪 handle 取得 worker 結果。獨立讀取已寫的檔案。 |
| Runner 在交付前突然退出 | CLI host 觀察背景程序退出或訊號，MCP host 觀察 STDIO 連線中斷。此時 worker 最後狀態與未交付的回答均未知。重啟 MCP 服務後嘗試原 handle，驗證記憶體結果已不可取，並確認沒有自動重跑。 |
| 中斷後再追問 | 先完成一輪並保留原生 ID 與 workspace，再中斷下一輪。若原生對話仍可用，main agent 可明確使用原三個欄位 resume；若首輪結果尚未送達，host 可能連 workspace 或 session ID 都未取得。已知檔案由 main agent 檢視。 |
| 交接 | A 繼續追問，B 的選定內容由新 worker 接手。核對新 worker 的回答引用該內容，並與 B 比對 ID 及 cwd。 |

正常完成、單輪逾時、標準 Tasks 取消與 CLI SIGTERM 的程序回收沿用 [Phase 1 驗收](../20261126_phase_01_isolated_response/LLD.md#標準-tasks-與程序回收)。Runner 突然退出的案例單獨量測，避免把未收到結果解讀為安全重試。

[原生與 fixture 實測、重現步驟及未驗證項目](./ACCEPTANCE.md)
