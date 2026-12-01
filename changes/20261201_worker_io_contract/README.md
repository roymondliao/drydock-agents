# Feature request：共用 worker 任務與答覆契約

Core、三家 adapter 與 CLI／MCP 已實作。三家原生 CLI 都已透過 localhost 模型替身完成結構化首輪與續接。agy 1.5.20 另由公開 CLI start 與 MCP Tasks resume 驗證相同 binding。[實際觀察與重跑命令](ACCEPTANCE.md#agy-原生跨入口驗收)

## 需求目的

Main agent 今天可以透過 CLI 或 MCP 派工，但即使指令明確要求按欄位回答，worker 只回一句文字也可能得到 `completed`。Drydock 已能辨認原生回合終態；這個 feature 讓它還能回答「收到的答案是否符合約定格式」，並在無法交付時告訴 main agent 哪一步失敗。

每一輪使用程式碼定義的同一份 Request 和同一份 Response。Main agent 可以只問一句話，也可附上背景與具體要求；同一份契約適用於問答、研究、審閱及工作目錄中的檔案任務。三家 adapter 都將 Response Schema 傳入原生 harness。Core 驗證格式；答案是否正確、檔案是否滿足需求、是否要請同一個 worker 重做，由 main agent 判斷。

## 使用情境

Main agent 要求「列出兩個部署風險」，worker 回傳合法的 answer，但只提到一個。Runner 交付該輪答覆，main agent 可用原 binding 追問「請補上第二個風險」。若 worker 根本漏了必填欄位，則交付格式診斷與可取得的原文。若 harness 或模型服務失敗，交付原生錯誤及可採取的下一步。上述情況都不觸發 Runner 自動重送。

## 交付依據

- [系統設計](DESIGN.md) 定義責任、資料流與結果判定。
- [低階設計](LLD.md) 定義欄位、原生接線、相容行為與驗收矩陣。
- [TASK-001](TASK-001-core-contract.md) 建立 Core 契約與格式診斷。
- [TASK-002](TASK-002-native-adapters.md) 接上三家原生 schema 與失敗證據。
- [TASK-003](TASK-003-cli-mcp-acceptance.md) 整合 CLI/MCP、更新操作文件並驗收。

## 完成條件

同一任務從 CLI 或 MCP 進入，得到一致的驗證與處置。三家 worker 的 start、resume 分別記錄 fixture 與原生實測證據。每份成功答覆均通過固定 schema；無法證明原生支援的組合逐項記錄為待驗。既有 dry 設定、私有 workspace、原生權限、登入、取消回收、無 runner 歷史等契約繼續適用。
