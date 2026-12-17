# 手動清理的原生行為驗證

2026-12-17，macOS。[系統設計](SYSTEM_DESIGN.md) · [需求](README.md)

此為實作前的原生工具及資料格式驗證。[整合驗收](ACCEPTANCE.md)另有實作後的測試結果。當時未測端到端確認、跨程序鎖或實際回收的磁碟區塊。所有寫入和刪除測試使用暫存 profile，未在日常或既有 worker profile 執行清理。既有 profile 僅用於唯讀核對目錄、檔案屬性、SQLite 結構與關聯筆數，沒有複製對話資料。

| 工具 | 實測結論 | 留待驗證 |
| --- | --- | --- |
| Claude Code 2.1.348 | 不同 session 可共用快照 inode，UUID 不足以證明獨占。 | 其他版本、還原流程及跨 session 的邏輯引用。 |
| Codex CLI 0.178.0 | 可從分頁結果重建本次測試樹。刪根會連帶刪除近期、已封存的孫對話。 | 其他來源與新版儲存格式的父子關係完整性。 |
| agy 1.5.32 | 指定主 ID 會連帶刪除子孫，按天數篩選會保護近期後代。 | 原生活躍保護、部分失敗回報及真實 worker 產生子對話的條件。 |

## Claude Code 快照

使用隔離 HOME、CLAUDE_CONFIG_DIR 及 CLAUDE_SECURESTORAGE_CONFIG_DIR。依[既有原生測試](../../tests/integration/test_claude_scoped_rule.py)的串流格式在 loopback 提供模擬模型回應，啟用 SDK file checkpointing。使用原生 `--safe-mode`、`-p` 和 Write 工具，先後以兩個新 UUID 修改同一個測試檔。每次先寫入不同的原文。再以 `--resume <A> --fork-session --session-id <C>` 從 A 分支。檢查三個 `file-history/<uuid>/` 目錄的檔案屬性。

| Session | 快照內容 | inode | 硬連結數 |
| --- | --- | --- | --- |
| A | old0 | 127879297 | 2 |
| B | old1 | 127879313 | 1 |
| C，由 A fork | old0 | 127879297 | 2 |

A 在 fork 前的連結數為 1，fork 後與 C 共用同一個檔案。刪除其中一個目錄項不會釋放該檔案的資料區塊。依需求保留共用快照。單一硬連結只表示沒有其他硬連結，不能排除其他邏輯引用。第一版未取得充分證據前保留快照，預估回收量排除這些檔案。

## Codex 分頁與連帶刪除

以隔離 HOME、CODEX_HOME 及空白工作目錄啟動原生 `codex app-server`。測試程式合成四個 legacy rollout，每個有 session_meta 和 user_message。A、D 為獨立 exec 對話，B 由 A 產生，C 由 B 產生。子對話的 source 帶有 thread_spawn.parent_thread_id。透過標準輸入輸出送出 initialize、initialized，再查詢 thread/list。使用 `modelProviders: []`、每頁一筆，走完 nextCursor。

| 操作 | 結果 |
| --- | --- |
| `sourceKinds: ["exec"]` | A、D |
| `sourceKinds: ["subAgent"]` | B、C |
| `sourceKinds: ["exec", "subAgentThreadSpawn"]` | A、B、C、D，updatedAt 為 Unix 秒 |
| `thread/archive` 封存 C | 一般列表剩 A、B、D，另查 archived=true 得到 C |
| 對 A 送出 `thread/delete` | 收到三個 thread/deleted 通知。重新查詢一般與封存清單並檢查 rollout，只剩 D。 |

B 和 C 的 `parentThreadId` 均為 null，`sessionId` 也無法直接對應根。實際回傳的 `source.subAgent.thread_spawn.parent_thread_id` 正確指向直接父節點。測試程式另加斷言確認兩條邊。

將 A、B、C、D 年齡分別設為 40、38、1、34 天並封存 C。直接呼叫原生刪除 A 仍會刪掉 C。另建同樣的隔離資料，以 30 天為界，驗證程式合併兩種列表並取整組最新時間，判定保留 A 組，未送出刪除，四個檔案均在。此為驗證程式的判斷，尚未接入 Drydock。

## agy 指定 ID 與時間精度

在隔離 HOME 的 `.gemini/antigravity-cli/conversations/` 建立三個空白 SQLite 測試庫。使用本機版本的資料表結構及全新 UUID，僅寫入合成 trajectory_meta，沒有對話內容。以檔案修改時間模擬 40、35、1 天前的三筆獨立對話。

| `agy conversations` 子命令 | 原生結果 |
| --- | --- |
| `list --limit 0` | 三個完整 UUID、各 40.0 KB、idle、修改時間顯示到分鐘。 |
| `clean --older-than 30d --dry-run` | 兩筆、80.0 KB，完整 UUID、main、日期，未顯示時分秒。 |
| `clean --dry-run <ID>` | 只列指定的一筆。多個完整 ID 也可預覽。 |
| `clean --older-than 30d --dry-run <ID>` | 退出碼 1，指定 ID 不可與篩選規則合用。 |
| `clean <ID> --yes` | 退出碼 1，將 --yes 當成對話 ID。 |
| `clean --yes <40天的ID>` | 退出碼 0，原生回報刪除一筆、40.0 KB。重列後保留 35 天與 1 天兩筆。 |
| 重刪同一 ID，或同時指定存在與不存在的 ID | 退出碼 1。這次混合 ID 測試中，存在的對話仍保留。 |
| `clean --older-than 50d --dry-run` | 退出碼 0，沒有符合的對話。 |

## agy 指定主 ID 的連帶刪除

[原生文件](https://antigravity.google/docs/cli/conversations/)說明規則篩選以整棵樹為單位。補測沿用原生 agy 1.5.32，每輪使用新的隔離 HOME，建立四個合成對話庫與一份 `conversation_summaries.db`。在摘要表以 `parent_conversation_id` 和 `nesting_depth` 建立 A → B → C 三層關係，另有獨立對照 D。同步設定資料庫檔案修改時間和摘要時間。原生預覽確認 A、D 為 main，B、C 為巢狀 subagent。此結構只用於測試，正式清理無須讀寫 SQLite。

| 操作 | 全部 40 天前 | 只有 C 改為 1 天前 |
| --- | --- | --- |
| `clean --older-than 30d --dry-run` | A 組及 D，共四筆 | 只有 D，保留整個 A 組 |
| `clean --dry-run <A>` | A、B、C | A、B、C，包含近期的 C |
| `clean --yes <A>` | 刪除三筆 | 同樣刪除三筆 |
| 重列清單並檢查對話庫檔案 | 只剩 D | 只剩 D |

兩次均由原生指令回報刪除三筆、120.0 KB。第二輪刻意繞過時間篩選來驗證指定 ID 的原生語意。Drydock 在這一輪必須排除 A 組。每組只需送出主 ID，無須逐一刪除後代或自行維護父子索引。

[agy adapter](../../src/drydock_agents/adapters/agy/adapter.py) 沒有明確停用所有原生 subagent。唯讀統計當下專用 profile 的 56 筆摘要，沒有一筆填入父對話 ID。這是該批樣本的觀察。本次未透過實際模型派工建立子對話，不能推論所有 worker 都能或都不能建立子對話。
