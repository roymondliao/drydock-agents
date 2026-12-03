# 本機瀏覽器 E2E 系統設計

## 派工流程

Main agent 在 CLI 或 MCP 的 start／resume 指定 `browser=true`、worktree 與測試 argv。Worker 在原生 sandbox 內修改程式，並可於同一輪觸發多次測試。每次執行都從該 worktree 的最新內容起動 app 與瀏覽器。Core 保存每次結果，讓 main agent 能辨別失敗後重跑成功、未執行及執行中斷。[需求與原生探針](README.md)

```mermaid
sequenceDiagram
    participant M as Main agent（CLI／MCP）
    participant C as Core Runner
    participant W as Native worker
    participant B as 本輪測試入口
    participant E as Drydock 的 host 子程序
    M->>C: start 或 resume，worktree、test_argv、browser
    C->>C: 驗證 worktree、測試入口與 worker 原生權限
    C->>W: 帶固定入口的原生命令與任務
    loop worker 需要測試時
        W->>B: 呼叫固定入口
        B->>E: 執行 Core 綁定的 argv
        E-->>B: 退出碼、輸出、測試產物
        B-->>W: 本次結果與可讀日誌
    end
    C->>B: 撤銷入口並回收執行中的測試
    C-->>M: worker 結果與各次測試紀錄
```

## 一輪派工裡的兩種程序

Drydock CLI 或 stdio MCP server 持有當輪授權。它啟動 sandbox 內的 worker，也在 worker 呼叫固定入口時，另行啟動專案的測試程序。後者使用 Drydock 自身的 OS 權限、host 網路及當輪 worktree。測試連線到 127.0.0.1 時可以使用該 host 已啟動的服務。專案自行決定啟動或連用服務、使用哪個瀏覽器、如何產生報告。

## 責任與隔離

| 元件 | 責任 |
| --- | --- |
| User／host 應用程式 | 允許 main agent 使用具備專案測試權限的 Drydock 程序。CLI 由呼叫環境啟動；stdio MCP 由註冊它的應用程式啟動。兩者皆繼承實際啟動環境的限制。 |
| Main agent | 每輪以 browser、worktree、test_argv 授權重跑指定命令。此授權包含 worker 剛修改且將由命令執行的程式碼。 |
| Core | 保存固定 argv、cwd 與逐輪 channel，執行並清理本輪測試，回傳退出碼和日誌。 |
| Codex／Claude Code／Agy adapter | 維持 worker 的原生 sandbox 與原有 web 政策，授權本輪 launcher 及 inbox。 |
| Worker | 編輯程式、觸發測試、閱讀結果並重跑。每次 resume 使用新授權。 |

## 可行性與部署決策

採用 CLI 與 MCP 共用的 host runner。Drydock 使用已配置好的專案環境，不需管理 Docker、Chromium 安裝或測試框架。若專案自己的測試 script 使用容器，由該 script 管理。測試程序有執行端帳號的權限；固定入口限制 worker 能要求哪條命令，無法限制該命令載入的程式碼能做哪些事。

macOS 上的互動式 Claude Code 已透過安裝後的 Drydock stdio MCP 派工及續接。Codex worker 修正頁面後重跑，收到 Chromium 點擊與斷言的結果。三家原生 worker 的個別驗收及測試環境見 [TASK-008](ACCEPTANCE.md#task-008)。
