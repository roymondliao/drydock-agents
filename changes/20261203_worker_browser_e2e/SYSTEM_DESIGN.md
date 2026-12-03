# 本機瀏覽器 E2E 系統設計

## 派工流程

Main agent 在 CLI 或 MCP 的 start／resume 指定 `browser=true`、worktree 與測試 argv。Worker 在原生 sandbox 內修改程式，並可於同一輪觸發多次測試。每次執行都從該 worktree 的最新內容起動 app 與瀏覽器。Core 保存每次結果，讓 main agent 能辨別失敗後重跑成功、未執行及執行中斷。[需求與原生探針](README.md)

```mermaid
sequenceDiagram
    participant M as Main agent（CLI／MCP）
    participant C as Core Runner
    participant W as Native worker
    participant B as 本輪測試入口
    participant E as 隔離 E2E runner
    M->>C: start 或 resume，worktree、test_argv、browser
    C->>C: 驗證請求、原生權限及隔離環境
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

以登入按鈕的例子來說，Codex、Claude Code 或 Agy 啟動的是負責讀寫原始碼的 worker。Drydock Core 在 host 上接收這個 worker 的執行請求；另一個測試程序在容器裡啟動 app 和 Chromium。Playwright 開啟的 `127.0.0.1` 指向這個測試容器。若專案平常使用主機上已啟動的開發伺服器，這個案例要由容器內的測試入口啟動相應服務。

圖中的「本輪測試入口」包含 worker 執行的小腳本與 Core 接收請求的程式。兩端透過檔案交換請求和結果。一次派工可以包含多次測試（attempt）；worker 修好程式後再呼叫腳本，就會新增一次測試。下一次派工會取得新的入口，即使它續接同一段原生對話。[目錄權限與執行步驟](LLD.md#固定入口與權限)

## 責任與隔離

| 元件 | 責任 |
| --- | --- |
| CLI／MCP | 共用 Core schema。CLI 接收布林旗標和既有 JSON argv，MCP 直接傳陣列。MCP 的 task handle 表示已排隊，準備失敗可由該 task 取得。 |
| Core Runner | 依當輪 deadline 管理 channel、容器、測試結果和回收。每輪生成獨立 binding，包括 resume。 |
| 三家 adapter 的 `plugins/browser.py` | 依有效的原生政策，授權固定 launcher 及當輪通信目錄；與 workspace 和 web 模組的輸出合併成一份 Command。 |
| 測試執行環境 | 在隔離環境內以指定 argv 執行專案測試。專案決定 app 如何啟動、使用哪個測試框架及其報告格式。 |

基本派工沿用既有生命週期。Browser 開啟時，`--web` 仍只影響 harness 原生 web 工具；E2E 的網路限於測試環境自己的 loopback。[現有 Runner](../../src/drydock_agents/core/runner.py) · [Adapter 重構設計](../20261203_adapter_refactor/SYSTEM_DESIGN.md)

## 可行性與部署決策

原生探針已在 macOS 驗證三家可透過檔案往返結果。Codex 和 Claude Code 直接啟動 Chromium 時遇到 Mach port 拒絕，Agy 在頁面導航時遇到本機連線拒絕。探針使用的 Seatbelt 規則仍可連到主機其他介面，且刻意啟用 Chromium 自身 sandbox 時測到 GPU 子程序退出。這些結果證明了固定入口的可行性；正式隔離環境需獨立驗收。

第一版選用本機 OCI 容器（Docker CLI）作為 browser 執行環境。TASK-001 在 macOS arm64 的 Docker Desktop 驗證唯讀專案快照、容器 loopback、host 隔離及 Chromium 點擊重跑，也分別驗證三家原生 shell 的逐輪 channel。只有 browser 任務依賴已啟動的本機引擎及已備妥的相容映像。映像由 host 選定，內含專案所需 runtime、瀏覽器與可離線使用的依賴；main agent 每輪仍只傳 worktree 和指令。若 host 原生政策無法隔離 channel，或容器無法完成本機瀏覽器探針，該組合回報不可用。[實作細節](LLD.md) · [TASK-001 結果與待驗組合](ACCEPTANCE.md)
