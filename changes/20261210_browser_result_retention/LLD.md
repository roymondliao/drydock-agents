# 瀏覽器結果保留機制低階設計

[需求與驗收](README.md) · [已確認的系統設計](SYSTEM_DESIGN.md)

## 接入點

| 位置 | 操作與責任 |
| --- | --- |
| `core/browser/round.py` | `BrowserRound._prepare()` 沿用現有 profile root、路徑隔離檢查與 UUID。建立結果、持有輪次鎖、建立通道，成功後提供已驗證的 browser root 給 runner。保留現有 launcher、inbox、replies、attempt 路徑及回傳格式。 |
| `core/browser/host.py` | 在既有 launch 與 reap 路徑記錄每次 attempt 的群組狀態。紀錄跟隨實際 launch task，包括呼叫端被取消後才取得 process handle 的情形。 |
| 新增 `core/browser/retention.py` | 集中儲存格式、跨程序鎖、到期判定、分批遍歷與刪除。提供 `schedule(root)` 和非同步 `stop()` 給 runner。重用 [files.py](../../src/drydock_agents/core/browser/files.py) 的目錄開啟與 mount 驗證。 |
| `core/runner.py` | 每個 Runner 擁有一個清理協調器。`enter_async_context(browser_round)` 成功後呼叫 schedule，再繼續準備 adapter。掃描不加入計算 worker 名額的 `_active`。 |
| CLI 與 MCP | 單次 CLI 在 dispatch 的 finally 停止清理。MCP 單一工具呼叫結束時可繼續掃描，server lifespan 沿用 Runner.shutdown() 通知停止。 |

## 磁碟契約

以下名稱均相對於本輪已驗證的 browser 根目錄。UUID 使用 runner 產生的 32 位小寫十六進位字串。維護目錄為帳號私有，控制檔以 0600 建立。時間統一以 UTC Unix 秒整數儲存，計算執行預算時使用單調時鐘。

| 路徑 | 內容與生命週期 |
| --- | --- |
| `.retention/scan.lock` | 固定 inode 的非阻塞排他 flock，跨 repo、CLI、MCP 共用。所有鎖 fd 都不可繼承。 |
| `.retention/scan.json` | v1 和 last_scan_finished_at。缺檔、壞檔或未來時間視為本次應掃描；無法安全開啟維護目錄時結束嘗試。 |
| `results/drydock-browser-<uuid>/round.json` | version、round_id、finished_at、abandoned_observed_at。初始兩個時間為 null；正常完成或首次確認異常停止只填其中之一。驗證版本、欄位與目錄名稱的一致性，矛盾或未知資料保留。 |
| 同目錄的 `round.lock` | runner 獨占至收尾。清理器只開啟既有鎖，不能替沒有標記的目錄補鎖。 |
| 同目錄的 `attempt-N/process.json` | 每個既有 attempt 目錄都是一筆啟動意圖。有效狀態為 starting、running（正整數 pgid）、stopped。檔案缺失或損壞等同狀態不明。已有的 output.log 與 artifacts/ 照常產生。 |
| `channel-<uuid>/` | UUID 配對至同一輪。沿用通道的私有權限與既有內容。清理器必須先驗證對應結果與輪次鎖。 |
| `.retention/deleting/<uuid>/` | 已通過到期判定並從 results/ 原子改名的輪次。專用目錄內的合法名稱是可續刪的狀態，部分內容消失也可繼續。 |

JSON 以同目錄私有暫存檔寫完再 replace。輪次目錄可以直接以正式名稱建立，依序建鎖、取得鎖，再原子發布 round.json；最後一步才讓它成為新版掃描候選。掃描器只在驗證標記且取得同一把鎖後採取動作。準備期間硬中止留下的無標記目錄依舊資料規則保留。若選擇更新通道實作，須同步保留正常關閉、準備失敗及取消時的清理行為。[目前輪次生命週期](../../src/drydock_agents/core/browser/round.py)

## 測試程序與收尾順序

1. 沿用現行「先建立 attempt-N，再啟動測試」的順序。建立目錄本身即讓未完成的 attempt 可被辨識。啟動前記 starting，取得以 start_new_session 啟動的子程序後立即記 running 和 PGID。若確知啟動失敗且沒有建立群組，可記 stopped。
2. 保留既有 shield 與 finally 回收群組的流程。以群組查詢確認已不存在才記 stopped。正整數 PGID 的 signal 0 查詢得到 ESRCH 表示群組不存在；成功、權限不足或其他錯誤都保留。這項檢查只觀察群組，回收仍由原 host 路徑負責。leader 退出本身不足以判定整組退出。[host](../../src/drydock_agents/core/browser/host.py) · [群組回收](../../src/drydock_agents/core/execution.py)
3. 正常結束、取消及 timeout 都走原有收尾：停止接單、處理在途 attempt、清通道。只有已確認所有 attempt 停止且通道收尾成功才發布 finished_at，最後釋放輪次鎖。維護 metadata 寫入失敗時保留既有 worker 回應，缺少正面證據的輪次留待後續判定。若輪次鎖或版本標記無法初始化，沿用無標記的輪次完成原本測試，略過其自動清理；既有 browser runtime 必要 I/O 失敗仍走原錯誤流程。

## 排程、批次與取消

schedule 在 event loop 內登記受 runner 持有的 task，只有成功的 browser start/resume 才呼叫。以已驗證 root 為鍵合併進行中的工作。schedule 本身不遍歷磁碟。done callback 取回例外並清除對應 task。清理失敗使用專屬的本機診斷，禁用向 console handler 傳播；診斷寫入失敗也靜默收尾。診斷可用 .retention/last-error.json 原子覆寫最近一次錯誤，僅含時間、相對項目與 errno。

每個 task 以 asyncio.to_thread 逐批推進同一份遍歷狀態。每批至多處理 32 個目錄項目，每次觸發的軟時間預算先取 5 秒，兩者均為可注入測試的內部常數。每次列舉、進入子目錄與刪除之前檢查停止旗標及 deadline。保留 scandir iterator 和遍歷堆疊到下一批，避免整目錄 listdir、排序或一次 rmtree。截止時間只約束繼續提交工作，無法搶占已進入核心的 I/O。

stop 先禁止新排程並設定跨執行緒的停止旗標，再等目前的一小批返回。取消 asyncio waiter 時仍保留並 shield 在途工作的 handle，最後才釋放 fd、鎖、iterator；任何時刻至多一批操作使用這些資源。MCP 關閉時與 worker shutdown 一起送出停止訊號。單次 CLI 在移除 signal handler 與退出 event loop 前完成這段收尾。正常 MCP 回傳與個別 worker deadline 不呼叫 stop。掃描不寫 stdout、stderr、工具通知或 TaskResult。

## 鎖內掃描與中斷恢復

1. 從已開啟且驗證的 root fd 開啟維護目錄與固定 scan.lock。嘗試 LOCK_EX | LOCK_NB，失敗即返回。在鎖內讀 scan.json，若距上次完成小於 604800 秒即返回。首次、失效或已滿間隔則先續刪待刪區，再從 browser/ 分批走訪各層。
2. 以可跨批次保留的目錄堆疊走訪 browser/。維護區另行處理續刪，其他目錄名稱不限。遇到輪次標記時驗證它位於建立端發布的實體目錄，避免副本觸發清理。以固定父目錄 fd 開啟結果和既有輪次鎖，非阻塞取得後重讀 round.json，核對實體目錄與名稱。重複遇到同一輪時應是冪等；已消失視為已處理。
3. 缺 finished_at 時逐批檢查每個 attempt。遇到 starting、缺失、未知狀態或仍存在的測試群組便保留；running 但確認群組已消失可視為停止。全部可確認後，首次才寫 abandoned_observed_at。確認停用後即可清理配對通道。觀察時間寫入或通道清理失敗則保留結果。
4. now 減有效結束或觀察時間達 1209600 秒才可移除結果。保留未來的輪次時間戳，不據此提前刪除。持輪次鎖原子 rename 到同一 mount 的待刪目錄；目的已存在時保留來源並記錄異常。移入之後才逐批刪除。遍歷採父目錄 fd 相對操作，核對開啟物件及名稱的 inode/device，一律不沿符號連結下行；待刪樹內的連結只 unlink。每層檢查 mount_identity，跨掛載處保留並記錄。
5. 完整列舉至結尾、未取消且無整體遍歷錯誤時才原子提交完成時間。單項錯誤可略過並在下一週期重試。若達預算、被取消或根目錄列舉失敗，保留原完成時間。下次從磁碟重查，已改名或已刪除的進度不回滾。極大的目錄或一連串很短的 CLI 呼叫可能讓完整掃描延後；以驗收量測判斷是否需調整批量與預算。

## 實作順序

| 任務 | 依賴 | 可驗證的交付 |
| --- | --- | --- |
| [001 儲存契約](TASK-001-storage.md) | 無 | 原子標記、輪次鎖與固定目錄邊界 |
| [002 輪次生命週期](TASK-002-round.md) | 001 | 真實 browser round 產生可驗證的停止證據 |
| [003 掃描與恢復](TASK-003-scan.md) | 001 | 對合成目錄樹執行分批、可中斷的清理 |
| [004 runner 整合](TASK-004-runner.md) | 002、003 | CLI、MCP 中的排程、靜默及收尾 |
| [005 端對端驗收](TASK-005-acceptance.md) | 004 | 跨程序、異常退出、時間邊界與原有契約的測試結果 |
