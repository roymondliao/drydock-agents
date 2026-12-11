# 讓 agy 依本輪 web 授權限制原生搜尋與瀏覽工具

狀態：已完成實作與驗收（TASK-001 至 TASK-004）。`dry-worker init` 會安裝受管 hook，CLI 與 MCP 派工執行唯讀預檢與逐輪環境覆寫，使用文件已同步更新。[系統設計](SYSTEM_DESIGN.md) · [低階設計與任務索引](LLD.md) · [原生驗證結果](VALIDATION.md) · [驗收紀錄](TASK-004-acceptance.md) · [Dry-Mode Worker](../../docs/Dry-Mode-Worker.md) · [專用 worker profiles](../../docs/Worker-Profiles.md#antigravity-cli)

先前 Drydock 在 agy 的 `web=false` 輪次僅加入 `read_url(*)` 和 `execute_url(*)` deny，並將 `web_search` 回報為 `native`，內建 `search_web` 可獨立於 URL 規則執行。本變更已讓 CLI 的 `--web` 和 MCP 的 `web` 欄位共同控制 agy 的原生搜尋與瀏覽工具。[現行 web policy](../../src/drydock_agents/adapters/agy/plugins/web.py) · [派工與續接](../../src/drydock_agents/adapters/agy/adapter.py)

## 每輪行為

| 呼叫 | runner 傳入 agy 的環境 | PreToolUse 命中時的 stdout |
| --- | --- | --- |
| 省略 web 授權或 MCP 指定 `web: false` | `DRY_WORKER_WEB=0` | `{"decision":"deny","reason":"Web access is disabled for this Drydock round."}` |
| CLI 指定 `--web` 或 MCP 指定 `web: true` | `DRY_WORKER_WEB=1` | `{"decision":"allow"}`，接續其他 hook 與原生權限檢查 |

每次 start、resume 都從該次請求覆寫環境值。hook 只有讀到精確的 `1` 才放行。缺值或其他值都回 deny。兩個分支的 handler 都以退出碼 0 回傳 JSON。終端命令的網路限制仍由原生 sandbox 決定。[官方 Hooks 文件](https://antigravity.google/docs/hooks/)

hook 使用固定的工具名稱 matcher：

```text
^(search_web|read_url_content|open_browser_url|read_browser_page|browser_subagent)$
```

## Profile 與既有設定

Drydock 給 agy 專用的 HOME，因此 profile 級 hook 位於 `~/.drydock-agents/agy/.gemini/config/hooks.json`。同一份固定規則可服務多個 repo 與並行 worker；每輪開關只透過程序環境傳遞。設定的安裝或升級須保留使用者自己的 hook 群組。遇到無法解析的既有檔案或同名群組衝突時要保留原檔並回報原因。設計時需涵蓋已存在的 profile、同時首次啟動，以及使用者直接以專用 HOME 執行 agy 時缺少環境值的行為。[profile 選擇](../../src/drydock_agents/core/profiles.py)

## 2026-12-11 原生探測

使用本機 agy CLI `1.5.28`、一次性 profile、兩個獨立工作目錄和 loopback 模型服務，同時送出兩個 `search_web` 呼叫。兩個 agy 程序共用同一份 hooks.json，並各自注入候選環境值。在 Drydock hook 後面另接一個固定 deny 的測試 handler，可從模型收到的拒絕原因判定呼叫到達哪一層，無須真的對外搜尋。

| 測試條件 | 原生工具回覆 |
| --- | --- |
| 值為 `0` | 回傳第一個 handler 的 `DRY_WEB_OFF`。 |
| 值為 `1`，第一個 handler 輸出 `{}` | 回傳空白原因的 hook deny。此版本應明確指定放行決策。 |
| 值為 `1`，第一個 handler 輸出 `{"decision":"allow"}` | 回傳第二個 handler 的 `NEXT_POLICY_DENY`。既有 deny 仍能攔截該呼叫。 |

後續原生驗證已涵蓋並行、同一 conversation 雙向 resume、缺值與無效值，並直接測試其餘四個名稱的可用性。Drydock CLI/MCP 正式接線與自動安裝留待設計及實作。[驗證方法與結果](VALIDATION.md)

## 驗收條件

- CLI 與 MCP 各自覆蓋開啟、關閉及預設值，並驗證同一 session 可在續接時雙向切換。由呼叫端預設的同名環境變數不能影響本輪決策。
- 五個名稱均命中 matcher，其他一般工具照常。實際原生測試區分工具未提供、工具遭 hook 拒絕、呼叫已通過 Drydock hook 這三種結果。
- 共用 profile 的兩輪同時執行時各自得到正確結果。既有 hook、URL deny 及 MCP deny 照常生效。
- 更新 `request.permissions`、舊版搜尋警告與使用文件，使回報符合已驗證的能力。對未驗證的 agy 版本、hook 未載入或初始化失敗，須明確定義診斷，避免把無法確認的狀態回報成已封鎖。
