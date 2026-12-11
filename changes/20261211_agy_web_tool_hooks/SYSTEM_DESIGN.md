# agy 每輪 Web 工具授權

狀態：已確認 hook 由 init 安裝，派工只讀檢查。[需求](README.md) · [原生驗證](VALIDATION.md) · [低階設計與任務索引](LLD.md)

## 規則由誰持有

`src/drydock_agents/adapters/agy/hooks.json` 是隨套件發行的規則來源。檔案只含一個由 Drydock 管理的具名群組 `drydock-web-tools-v1`。matcher 使用需求中列出的五個完整名稱。command handler 讀取 `DRY_WORKER_WEB`，精確等於 `1` 時輸出 `{"decision":"allow"}`，其他值一律輸出帶原因的 deny。兩條路徑都以 0 退出。handler 可用固定的 shell 條件與 printf 完成，無須引用 repo 工作目錄、載入 Python 或把任務文字插入命令。

agy adapter 以 `importlib.resources.files()` 讀取此資源。wheel 驗收從 repo 外執行，確認安裝後仍讀得到同一份 JSON。[既有套件資源用法](../../src/drydock_agents/adapters/claude/adapter.py)

## 初始化與升級

1. 使用者在 `dry-worker init` 選擇設定 agy。`initialize_backend()` 先建立或驗證專用 profile，再呼叫 agy 的安裝函式，最後才詢問是否登入。選擇略過登入的使用者也能完成 hook 設定。其他 backend 不需實作 hook 安裝。[初始化入口](../../src/drydock_agents/core/initialization.py)
2. 安裝目標是所選 agy profile 的 `.gemini/config/hooks.json`。缺檔時建立；檔案存在時只合併 Drydock 群組，保留其他群組及其順序。重跑時若內容一致就不寫檔。重複初始化以穩定的 profile 鎖序列化，在同目錄寫好暫存檔後原子替換；若讀取後發現他方已修改原檔，回報衝突並保留其內容。
3. JSON 損壞、目標路徑為符號連結、同名群組內容衝突時，初始化回報實際路徑及原因。未來升級只替換能辨識為已發行舊版的 Drydock 群組。對使用者自訂過的同名群組沿用衝突處理。

## 派工與續接

CLI、MCP 共用 agy adapter。每次 start 和 resume 都從本次 `TaskResult.web` 產生 `DRY_WORKER_WEB=1` 或 `0`，經 `Command.env_overrides` 傳給 agy。兩個值都必須明確設定，使啟動 Drydock 的 shell 環境與上一輪的選擇無法意外授權本輪。每輪只讀 profile；共用一個 HOME 的並行 worker 各自繼承自己的值。[agy adapter](../../src/drydock_agents/adapters/agy/adapter.py) · [環境合併](../../src/drydock_agents/core/execution.py)

| 本輪請求 | Drydock hook | 既有政策 |
| --- | --- | --- |
| 省略 web 或 web=false | 拒絕匹配的工具 | 繼續加入 URL deny 並保留既有 MCP、URL 與終端政策 |
| web=true | 放行至下一道檢查 | 繼續尊重其他 hook、原生 ask／deny 與終端 sandbox |

手動以同一專用 HOME 啟動 agy 時也會載入全域 hook。缺少此環境變數時預設拒絕；日常 agy HOME 不在安裝範圍。

## 既有 profile 與派工失敗

對要求關閉 Web 的 agy 輪次，在交付 prompt 前唯讀檢查已安裝的 Drydock 群組、啟用狀態、matcher、handler 與支援的 minor 與平台。若缺少、遭變更、停用或版本能力未知，回傳設定診斷並提示重新執行 `dry-worker init` 或確認版本支援。這涵蓋升級前的 profile，以及 MCP 自動建立、尚未經過 init 的 profile。明確允許 Web 的輪次不依賴 Drydock 的拒絕規則，可繼續沿用自身原生政策。

預檢能確認磁碟上的規則，但不能保證 agy 執行每次 hook 都成功。原生 hook 執行錯誤可能被忽略；權限摘要應標明實際採用的 hook 政策，而非宣稱整個程序已斷網。只有在確認規則與版本能力後，才更新原本「搜尋仍由原生工具提供」的警告。[原生驗證邊界](VALIDATION.md) · [官方 hook 行為](https://antigravity.google/docs/hooks/)

## 驗收

- 以有登入與對話資料、尚無 Drydock hook 的舊 profile 派工：預設關閉 Web 時，CLI 與 MCP 在送出 prompt 前提示執行 `dry-worker init`，且不寫 hooks.json。執行 init 選擇 agy 並跳過登入後，可重試原任務；驗證既有憑證、對話與其他 hook 皆保留。若第一次派工就明確授權 Web，直接沿用原生政策。

- 從 wheel 執行 init，覆蓋新 profile、已有其他 hook、重跑、同名衝突及兩次並行 init。檢查非 agy backend 與一般使用者 HOME 均未被寫入。
- 從 CLI 與 MCP 驗證 start／resume 的預設、明確開啟、雙向切換與父程序同名環境變數覆寫。並行工作期間 hooks.json 內容應保持一致。
- 使用原生 agy 驗證 `search_web` 在關閉時被 Drydock 拒絕、開啟時仍受既有 deny 約束，一般 `read_file` 正常。其他四個名稱在已測 headless 環境回覆 unknown tool，只能宣稱 matcher 已涵蓋。
- 舊 profile、未支援版本與毀損設定須有可辨識的診斷。測試 CLI 與 MCP 都不會在要求關閉 Web 卻無法確認規則時開始執行任務。
