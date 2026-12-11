# agy Web 工具授權低階設計

[需求](README.md) · [系統設計](SYSTEM_DESIGN.md) · [原生驗證結果](VALIDATION.md)

## 套件規則與比對契約

新增 `src/drydock_agents/adapters/agy/hooks.json`，以 `importlib.resources.files("drydock_agents.adapters.agy")` 讀取。安裝與派工檢查共用此資源。內容只有一個群組：

```json
{
  "drydock-web-tools-v1": {
    "enabled": true,
    "PreToolUse": [{
      "matcher": "^(search_web|read_url_content|open_browser_url|read_browser_page|browser_subagent)$",
      "hooks": [{
        "type": "command",
        "command": "if [ \"${DRY_WORKER_WEB:-0}\" = 1 ]; then printf '%s' '{\"decision\":\"allow\"}'; else printf '%s' '{\"decision\":\"deny\",\"reason\":\"Web access is disabled for this Drydock round.\"}'; fi"
      }]
    }]
  }
}
```

handler 只讀自己的程序環境，兩條路徑都以 0 退出。allow 交回 agy 繼續評估其他政策。原生驗證已確認 1.5.28 對空物件的處理不同於明確 allow。匹配範圍不延伸到終端命令、MCP 工具或未列出的工具。

## 初始化操作

在 agy adapter 新增 `install_web_hook(profile: Path)` 與 `verify_web_hook(profile: Path)`。前者只由 `initialize_backend()` 在選到 agy 且 `select_profile(create=True)` 成功後呼叫，位置在 `confirm_login()` 前。略過登入一樣完成安裝。若使用者在後面的登入提示取消，已完成的 hook 安裝保留；沿用既有「所有選定 backend 初始化成功才保存啟用清單」的順序。[初始化](../../src/drydock_agents/core/initialization.py) · [CLI](../../src/drydock_agents/interfaces/cli.py)

目標固定為 `<profile>/.gemini/config/hooks.json`。使用已驗證的專用 profile，逐層以目錄 fd 開啟，拒絕跟隨符號連結。安裝可建立缺少的子目錄。只接受帳號擁有的正常設定檔，嚴格解析 JSON object，拒絕重複鍵。比對 Drydock 群組時忽略空白與物件鍵順序，但比對值的 JSON 型別、陣列順序及所有欄位，避免把數字 1 當成布林 true。

| 讀到的狀態 | 安裝動作 |
| --- | --- |
| 缺檔或缺少 Drydock 群組 | 建立或追加套件群組。保留其他群組的內容與先後順序。 |
| Drydock 群組與套件一致 | 直接成功，保留原檔內容、inode 與修改時間。 |
| 同名但內容不同，含 enabled=false | 回報衝突並保留原檔。首版沒有可自動覆寫的歷史版本。未來遷移只接受能辨識的已發布舊規則。 |
| JSON 損壞、讀寫權限不足或路徑不安全 | 回報目標路徑及修復方式，不將設定檔內容帶入診斷。 |

使用此 profile 下固定的鎖檔序列化 init 寫入者。取鎖後重新讀取，在同目錄以私有暫存檔完整寫入並同步，再原子發布。發布前重查原檔身分與內容，發現變動就放棄；初次建檔使用排他發布，避免覆蓋剛出現的檔案。既有檔案原子替換可防止讀者取得半份 JSON。其他編輯器若不使用同一把鎖，最後檢查與替換間仍有競爭窗口。例外時關閉 fd、釋放鎖並清除本次未發布的暫存檔。

## start、resume 與唯讀預檢

1. CLI 和 MCP 沿用現有 request schema，省略 web 時值為 false。Runner 已選好 profile 並取得 harness 版本。將預檢放在 agy 的 `prepare_command()` 中，在原生權限查詢和交付任務前執行。預檢本身只讀設定，不建目錄、不修檔、不取得安裝用的寫入鎖。[Runner](../../src/drydock_agents/core/runner.py) · [AgyAdapter](../../src/drydock_agents/adapters/agy/adapter.py)
2. web=false 時先核對 hook 能力，再以相同的群組比對契約驗證磁碟設定。首版採原生實測組合 macOS / agy 1.5.28。能力判定獨立於 browser 與 workspace access；現有 `supports()` 以 minor 比對，需支援精確版本條件或提供 agy 專用判定，不能從此次探測推論整個 1.5.x。web=true 可在舊 profile 直接按原生權限派工。
3. 在 `AgyAdapter.command()` 建立任務命令時，於現有環境覆寫值加入 `DRY_WORKER_WEB = "1" if task.web else "0"`。start 和 resume 使用各次 request 的值，無條件覆寫父程序同名值；保留既有 profile、深度限制、URL deny 與原生權限合併。兩個入口共用這條路徑。[環境合併](../../src/drydock_agents/core/execution.py)
4. 在 `request.permissions` 沿用 `web` 與 `web_url_access`。建議 `web_search` 對已通過預檢的關閉輪次回報 `deny_by_hook`，開啟時回報 `native`。刪除成功關閉時舊有的「仍可搜尋」警告，保留 `context_filter=partial` 和不相關警告。此欄位描述配置政策。agy 可能忽略 handler 的執行錯誤，預檢也不能防止使用者在派工中修改檔案。

## 診斷與相容性

沿用 `WorkerError` 與既有 CLI/MCP 錯誤輸出。建議將內部診斷映射為既有 `configuration_invalid`，區分下列補救方式：[錯誤對照表](../../src/drydock_agents/core/errors.py)。

| 情境 | 呼叫端應收到的資訊 |
| --- | --- |
| 初始化時同名衝突或檔案損壞 | 說明位置與原因，提示修正衝突或 JSON 後再跑 init；保留使用者設定。 |
| 關閉 Web 時缺少或停用規則 | 在送出 prompt 前返回。缺少時提示 `dry-worker init` 選 agy、可跳過登入。規則遭改寫或停用時提示先處理衝突。 |
| 關閉 Web 時無法確認版本能力 | 提供偵測到的版本與已驗證組合。重新 init 不能解決版本不相容。 |
| 明確啟用 Web | 帶入 1，依既有原生政策執行。使用者自己的 deny 仍可拒絕呼叫。 |

## 任務依賴

| 任務 | 依賴 | 交付 |
| --- | --- | --- |
| [001 套件規則與比對](TASK-001-hook-contract.md) | 無 | 隨 wheel 發行的群組、唯讀比對與能力判定 |
| [002 init 安裝](TASK-002-init-install.md) | 001 | 專用 profile 的合併、衝突與升級行為 |
| [003 逐輪派工](TASK-003-dispatch.md) | 001 | start／resume 預檢、環境與診斷 |
| [004 整合驗收與文件](TASK-004-acceptance.md) | 002、003 | CLI／MCP、同時派工、wheel、使用說明 |
