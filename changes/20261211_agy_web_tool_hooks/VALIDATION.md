# agy 每輪 Web 工具授權的原生驗證

2026-12-11，macOS，agy CLI 1.5.28。結論：在實測的 headless 環境中，可以用固定的 profile hook 和每程序環境值控制 `search_web`。另外四個候選名稱在這個環境沒有註冊。

兩個 agy 程序共用暫存 profile 與固定 hook，使用獨立工作目錄及 loopback 模型服務。DRY_WEB_OFF 表示 Drydock hook 拒絕呼叫；NEXT_POLICY_DENY 表示工具已通過第一層，接著被測試用的第二個 handler 拒絕。各輪均從工具回覆核對結果，resume 同時核對 conversation ID。所有輪次完成後，hooks.json 的內容與初始版本一致。

## 原生結果

| 情境 | 工具回覆或觀察 |
| --- | --- |
| 並行 start，A=0，B=1 | A 收到 DRY_WEB_OFF；B 收到 NEXT_POLICY_DENY。 |
| 同 conversation 並行 resume，A 改為 1，B 改為 0 | A 收到 NEXT_POLICY_DENY；B 收到 DRY_WEB_OFF。 |
| 父程序帶入 1、本輪覆寫 0；或明確移除變數；或值是 yes | 三者的搜尋呼叫都收到 DRY_WEB_OFF。 |
| 非匹配工具 read_file | 各輪均成功讀到本輪測試檔案內容。 |
| read_url_content、open_browser_url、read_browser_page、browser_subagent | 工具宣告中沒有這四個名稱。逐一要求執行，agy 均回覆 unknown tool。只驗證 matcher 對字串的匹配，未驗到原生 hook 拒絕這四種工具。 |

## 設計討論邊界

- 已驗證環境值可逐程序傳遞，包含 resume；profile 不需要隨每輪改寫。
- web=true 表示通過 Drydock 的 hook。此次驗證看到後續 handler 的拒絕；實際外網搜尋成功與否取決於帳號、網路與其他原生政策。
- 本次直接走 adapter 的原生命令。CLI/MCP 請求接線、安裝與合併使用者 hooks、其他 agy 版本，以及 hook 本身執行失敗時的產品行為，都還需要設計及驗收。
