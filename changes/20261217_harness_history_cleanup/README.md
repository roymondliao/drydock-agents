# Feature request：手動清理 worker 的原生聊天記錄

八項任務已完成。[整合驗收](ACCEPTANCE.md) · [系統設計](SYSTEM_DESIGN.md) · [原生驗證紀錄](VALIDATION.md) · [低階設計與任務索引](LLD.md)

## 要解決的問題

CLI 和 MCP 共用[專用 worker profile](../../docs/Worker-Profiles.md)。任務結束後，harness 保留對話供後續 `resume`。使用者需要一個指令清理長期累積的聊天記錄，釋放磁碟空間。

## 第一版範圍

只由使用者手動執行 `dry-worker cleanup`，每次必須指定 `--older-than`，沒有預設保留天數。清理範圍涵蓋專用 profile 內由 CLI 或 MCP 派工留下的對話。第一版不提供 MCP 清理工具、不排程，也不在 `init`、`start` 或 `resume` 時清理。Drydock 不修改各家原生保留設定。

## CLI 契約

`dry-worker cleanup --help` 需說明必填格式、時間邊界、作用範圍及預覽方式。建議第一版只接受正整數天數加小寫 `d`，與 agy 的天數格式一致。下列為預期說明文字。

```text
Usage: dry-worker cleanup --older-than <Nd> [--backend BACKEND] [--dry-run]

  Permanently delete worker conversations older than the specified age.

  --older-than <Nd>  Required. Enter a positive whole number followed by d.
                     For example, 7d means strictly older than 7 × 24 hours.
                     There is no default. Required even with --dry-run.
  --backend BACKEND  Limit cleanup to claude, codex, or agy.
                     Omit to check all configured backends.
  --dry-run          Preview matching conversations without deleting them.
  --help             Show this message and exit.

Examples:
  dry-worker cleanup --older-than 7d --dry-run
  dry-worker cleanup --backend claude --older-than 30d --dry-run
  dry-worker cleanup --backend claude --older-than 30d
```

除查閱說明外，省略選項、未給值或輸入無效值（例如 `0d`、`-1d`、`7`、`1.5d`、`24h`、超出可計算範圍）均在掃描前以用法錯誤結束，提示正確範例。根指令 `dry-worker --help` 也要列出 cleanup 並提示必填的 `--older-than`。

預覽不刪除任何資料。執行前顯示各家候選筆數、可估算的空間與刪除後無法續接的提醒，取得確認後才執行。

## 各家清理方式（設計提案）

| Harness | 專用 profile | 如何選取與刪除 |
| --- | --- | --- |
| Claude Code | `~/.drydock-agents/claude/` | 依[官方資料目錄說明](https://code.claude.com/docs/en/claude-directory#clear-local-data)，由 Claude adapter 掃描已知目錄，以 session UUID 歸組主對話與專屬資料，保留跨對話共用資料。 |
| Codex | `~/.drydock-agents/codex/` | 用 [App Server](https://learn.chatgpt.com/docs/app-server) 的 `thread/list` 明確包含 `exec` 來源，逐頁依 `updatedAt` 篩選。以 `thread/delete` 刪除。先確認[連帶刪除的子對話](https://github.com/openai/codex/pull/25018)也符合條件。 |
| agy | `~/.drydock-agents/agy/` | 以專用 HOME 執行 `agy conversations clean --older-than <Nd> --dry-run` 預覽。確認後重驗整組成員與時間，只傳入核准的主 ID，由 agy 一併刪除其後代。 |

Claude Code 的 [`claude purge`](https://code.claude.com/docs/en/cli-reference) 以專案為單位，無法按天數篩選，會連同專案記憶等資料一起移除。[決定保留期限的 `cleanupPeriodDays`](https://code.claude.com/docs/en/settings-reference#cleanupperioddays) 在 session 啟動後觸發背景清理。兩者均不作為本指令的實作方式。

## Claude Code 的清理設計提案

沿用 [Core 的 profile 選取與權限檢查](../../src/drydock_agents/core/profiles.py)，以 `create=False` 取得 Claude 派工時用作 `CLAUDE_CONFIG_DIR` 的目錄。找不到時不建立、不回退到日常 profile。無須讀取 `settings.json`、解碼專案目錄名或解析聊天 JSONL。

下表是 Claude adapter 的掃描白名單。Core 負責傳入截止時間、顯示預覽與要求確認。預覽與執行共用同一份候選清單。

| 相對於 Claude profile 的路徑 | 處理方式 |
| --- | --- |
| `projects/<project>/<uuid>.jsonl` | 以主檔辨識一筆 session，最後才刪除。 |
| `projects/<project>/<uuid>/subagents/` | 納入同一組子對話。 |
| `projects/<project>/<uuid>/tool-results/` | 納入該對話專用的大型工具輸出與圖片副本。 |
| `projects/<project>/<uuid>/mcp-tasks/` | 和其他關聯檔案一樣按修改時間判斷。不讀取任務內容、不查詢完成狀態。使用者確認清理後，即使任務未完成，過期的本機續接資料也會一併刪除。 |
| `file-history/<uuid>/` | 只有能確認快照由該對話獨占時才納入。無法確認時保留快照，從預估釋放量扣除並明示。 |

1. **辨識**。逐一列舉 `projects/` 的直接子目錄，從主檔名稱取得 UUID，只查找表列的對應路徑。不全域搜尋相同 UUID。無主檔的目錄與備份不自動清理。直接按白名單路徑存取，不列舉 UUID 目錄下的其他項目。白名單外的目錄不掃描、不分類、不計入時間或大小，也不阻擋清理。同 UUID 在多個專案出現、白名單路徑含符號連結或白名單掃描不完整時，跳過該組。只記錄路徑、檔案身分、大小、修改時間及跳過原因。
2. **篩選**。以主檔和白名單內專屬關聯檔案中最新的修改時間（mtime）近似最後活動時間。即使主檔已 40 天未修改，若工具輸出或子對話 2 天前仍有寫入，指定 `--older-than 30d` 時保留整組。每組計為一筆對話，預估大小只加總準備刪除的檔案。
3. **避免與派工衝突**。建議各家 CLI 和 MCP worker 執行期間共用各自的 profile 讀鎖。使用者確認後，cleanup 嘗試取得非阻塞獨占鎖，忙碌時跳過 Claude 並提示稍後重試。等待確認期間不持鎖。鎖只能協調參與此機制的 Drydock 程序，無法偵測直接使用同一 profile 的外部 CLI，需在說明中提醒避免並行使用。
4. **重驗與刪除**。只重驗已確認的白名單範圍。範圍內的檔案身分、大小、修改時間或子檔清單改變，或路徑出現符號連結時，跳過整組。以目錄描述符為基準操作，不追蹤連結。先逐檔移除已確認的專屬資料，再嘗試移除空目錄。UUID 目錄仍非空時保留目錄並繼續刪除主檔，不視為失敗。禁止對整個專案或 UUID 目錄直接遞迴刪除。途中失敗時停止該組並回報已刪與未刪數量，不能假設多檔刪除具原子性。
5. **保留其他資料**。保留 `memory/`、`history.jsonl`、憑證、設定、workspace 和使用者交付產物。

## 驗收條件

1. 以本次指令開始時間往前推 N × 24 小時，所有 backend 共用同一截止時間。只有最後活動時間早於此界線的對話才可刪除。恰好落在截止時間、近期、正在派工或無法確認最後活動時間的對話都保留。Claude 的 MCP 任務完成狀態不作為篩選條件。刪除前再次檢查，若任一子對話須保留，跳過會連帶刪除它的整組操作。
2. 只處理指定 profile 內可辨識的聊天記錄與專屬關聯資料。跳過符號連結、外部路徑及未知格式。保留日常 profile、登入憑證、設定、hooks、workspace 和[瀏覽器測試結果](../20261210_browser_result_retention/README.md)。
3. 按 backend 回報刪除、跳過、失敗筆數與可確認的釋放空間，不輸出聊天內容。單一 backend 失敗不影響其他 backend。
4. 在隔離 profile 測試預覽、取消、確認、重跑及預覽後續接。驗證同一 Claude 專案中僅過期的對話被刪除，近期對話仍可續接，專案記憶不變。確認一般派工不觸發 Drydock 清理。
5. 確認兩層 `--help` 無須提供天數。一般執行及預覽缺少合法天數時均不掃描、不啟動 harness。測試不同天數能改變候選清單。
6. Claude 測試涵蓋子對話較新、派工持鎖、確認後新增白名單內的子檔、符號連結替換和部分刪除失敗。核對跳過原因與實際刪除數量。
7. 以隔離的 Claude profile 驗證近期工具輸出、重複 UUID 及共用快照。預覽只計入可刪除項目，執行後保留其他 session 及使用者產物。
8. 主檔與所有白名單檔案都過期時，即使 `mcp-tasks/` 含未完成任務，也能清理整組。若只有 MCP 任務檔近期更新，保留整組。
9. 在 UUID 目錄下放入白名單外的子目錄，並在確認前新增檔案。驗證不讀取該子目錄，預覽數字不變，已確認的過期資料照常移除，其他檔案與其父目錄保留。
