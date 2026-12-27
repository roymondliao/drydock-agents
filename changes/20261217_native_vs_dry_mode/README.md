# Feature request：比較 Native 與 Dry Mode 的任務耗時和 token 用量

2026-12-22 更新。目標架構採用 Shared Runtime Image Mount。已在三個官方環境完成無憑證啟動測試，完整 Harbor Trial 與訂閱評測仍待驗證。

[系統設計](SYSTEM_DESIGN.md) · [LLD 與開發順序](LLD.md#開發順序) · [離線驗證與待測項目](VALIDATION.md) · [評測子專案](../../evaluation/README.md)

## 為什麼要做

Drydock 透過專用 profile 和各家 harness 的啟動設定減少不必要的載入，但也增加了程序啟動、權限預檢與結果處理的時間。使用者需要知道，對同一個模型、同一題和相同驗收標準來說，這些取捨最後帶來多少差異。

1. **速度**。從下達命令到完整結果可用，Dry Mode 快或慢多少？
2. **用量**。輸入、未快取輸入、輸出與總 token 各自增加或減少多少？
3. **完成品質**。兩種模式是否都通過原題測試？哪些題目只有一邊完成？

希望其他人 fork 後能用自己的訂閱和同一份題單重跑，也能不呼叫模型、只靠已保存的數據重算報告。結果應能呈現退步及不確定性。較快或較省都不是功能驗收的通過條件。

## 第一版比較範圍

每家 harness 獨立比較 **Native** 與 **Dry Mode**。Native 直接使用原生非互動 CLI，保留一般載入行為。Dry Mode 透過既有 `dry-worker start` 派工，包含 Drydock 的實際啟動、過濾、權限檢查與回覆封裝。比較結果代表這兩條完整執行路徑的差異，不能單憑 token 差值推論某一項 skill 或 MCP 的個別成本。

| 公開題庫 | 選題 | 比較重點 | 判定方式 |
| --- | ---: | --- | --- |
| [HumanEval](https://github.com/openai/human-eval) | 5 題 | 短程式生成時的固定成本 | 每次產生一份 completion，隔離執行原題測試 |
| [Terminal-Bench 2.1](https://hub.harborframework.com/orgs/terminal-bench/datasets/terminal-bench-2-1/5/readme) | 10 題 | 多步驟、工具操作與工程任務 | 由 Harbor 執行原題 verifier 並保留原始分數 |

| Harness | Native 入口 | Dry Mode 入口 | 配對數 | 初次執行次數 |
| --- | --- | --- | ---: | ---: |
| Claude Code | `claude -p` | `dry-worker start --backend claude` | 15 | 30 |
| Codex | `codex exec` | `dry-worker start --backend codex` | 15 | 30 |
| Antigravity CLI | `agy -p` | `dry-worker start --backend agy` | 15 | 30 |
| **完整計畫** | | | **45** | **90** |

每題每種模式只執行一次。一次任務可能包含多個模型請求，90 次是完整計畫的任務數，不能當成 API 請求數或訂閱扣額。這是小樣本配對觀察，報告必須標明子集與樣本數，不能當成完整題庫排名。

### 選題與成本控制

- 正式執行前將題庫版本、題號、選題方法、固定順序與排除理由保存在 repo 可追蹤的題單中。使用公開原題及其驗收機制，不自行出題或按測試表現換題。已固定 [v1 題單](../../evaluation/manifests/v1.json) 與[選題方法](../../evaluation/manifests/README.md)。
- 優先選 CPU 可執行、不需額外付費服務且符合本機資源的題目。記錄映像架構、外部依賴與 Apple Silicon 相容性。不可偷偷換題或降低驗收標準來處理不相容。
- 支援按 harness、題庫及題號縮小範圍。執行前顯示配對數、預計新增執行次數、已完成和受阻項目。列出計畫、檢視環境及重算報告不發送模型請求。
- 預設不重試失敗或逾時的任務。中斷後可接續未執行項目。重跑須明確選取，保留每次結果，禁止只挑最好的一次。未明的執行結果不能直接當作未執行。
- 先以一個 harness、一道已選定的 Terminal-Bench 題目跑一對。若沿用同一評測批次、原始題序與完整設定（含並行上限），該對納入正式結果，避免重複消耗。

## 映像與排程

- **共用工具**。保留每題原始環境。按平台與相依性準備一份含 Claude Code、Codex、agy、Drydock、Python 和計時工具的 Runtime Image。每個 Agent 容器將它唯讀掛載至 `/opt/drydock-eval`。同一配對須核對題目與 Runtime 兩個 digest，各自建立全新容器、工作區與 session。
- **統一題庫介面**。Terminal-Bench 沿用 Harbor Task。HumanEval 按需轉換並保留原測試與單份 completion 規則。新增題庫共用同一個 Harbor Trial 執行器。15 題是 v1 樣本，題數、配對數與報告分組均由題單決定。
- **Dynamic Pair-first**。優先安排同題同家的 Native 和 Dry。通過並行驗證時可同時執行。任一槽回收後立即補入下一筆可執行工作，可跨題。全機評測容器合計最多兩個，含同時存在的服務與 verifier。依資源、認證及限流狀態降載或延後。
- **恢復**。Callback 將進度與原始量測寫入同一 SQLite 資料庫。Ctrl+C 停止新派工，已啟動的 Agent 完成後繼續驗收，既有驗收與清理完成後暫停。續跑不重送可能已消耗額度的試次。

詳見[映像管理](SYSTEM_DESIGN.md#共用-runtime-image-mount)、[動態排程](SYSTEM_DESIGN.md#以題目與模式排程)及[驗證紀錄](VALIDATION.md#runtime-掛載驗證)。

## 公平比較條件

每一對共用題目內容、交付位置、題庫版本、驗收方式、harness 版本、模型、可對齊的推理強度、訂閱帳號、工具權限、網路政策、資源及逾時。使用各自乾淨的環境與全新 session，禁止沿用先執行一方的產物、聊天歷史或解答。

Native 使用可重建的評測設定，Dry 使用其專用 profile。記錄兩組配置的規則、skills、plugins、MCP 和實際可觀察到的載入差異。無法確認的項目註明未知。不要為了放大差距替 Native 額外加入與題目無關的設定。依固定題序交替兩種模式的派工優先權，記錄快取命中及異常狀況。無法對齊必要條件時標為不可比較並解釋原因。

## 量測與報告

| 優先級 | 指標 | 口徑 |
| --- | --- | --- |
| P0 | 任務耗時 | 同一計時器從啟動被測命令前到程序結束且完整輸出收妥。環境建置、登入及事後評分另計。 |
| P0 | Input tokens | 正規化後的總輸入，包含已快取輸入 |
| P0 | Cached input tokens | 總輸入中由快取讀取的部分 |
| P0 | Uncached input tokens | 總輸入減快取讀取 |
| P0 | Output tokens | 原生工具回報的輸出，標明推理 token 的可見範圍 |
| P0 | Total tokens | 總輸入加輸出，快取不重複計算 |
| P0 | 通過率 | 原題驗收通過數與有效嘗試數，同列失敗、逾時、受阻、結果未明及未執行數 |
| P1 | 工具呼叫次數、費用 | 僅在有可靠資料時呈現，費用估計不可視為訂閱的實際支出 |

以 `evaluation/.eval-run/evaluation.db` 保存必要資料，按需離線產生 Markdown、JSON 或 CSV。按 **harness × 題庫** 分開呈現兩組通過率、各指標的有效配對數、兩組中位數、逐題節省率中位數與逐題明細。只有兩邊都通過且該指標有效的配對才計算效能差異。單邊失敗仍列入完成品質比較。缺值用 N/A，保留零值與負改善。詳細公式與分母見[計算口徑](SYSTEM_DESIGN.md#計算口徑)。

## 專案與認證邊界

- 評測放在同一個 repo 的 [evaluation/](../../evaluation/)，使用獨立的 uv 專案、鎖檔與虛擬環境。Drydock 不增加評測 CLI、MCP tool、執行期依賴或認證例外。
- Host 使用 `~/.drydock-eval/<backend>/` 保存評測專用認證或安全儲存位置的引用，此目錄只放登入資料。執行結果與失敗紀錄放在 `evaluation/.eval-run/`（不納入版控）。不可讀取日常 profile 或既有 `~/.drydock-agents/` 的登入資料作為預設值。
- 評測登入由使用者執行 `init --harness H` 觸發：建立 `~/.drydock-eval/<backend>/`，以一次性登入容器執行各家原生 OAuth，登入後移除容器。登入後由使用者執行 `init --harness H --check`，以新容器顯示登入狀態並自行確認。trial 複製登入資料使用，harness 更新的 token 檢查後寫回同一目錄，其他檔案不寫回。Native 和 Dry 共用訂閱來源，各自持有獨立的執行狀態。容器不帶 API Key，不會自動改走付費 API。
- 禁止將 OAuth 放入 Docker Image。評測期間不將認證來源掛入 Agent 容器，可寫的認證暫存只允許使用受控的 tmpfs。Agent 執行期間，模型下的命令與 CLI 是同一個身分，讀得到憑證，這是已接受的限制。外洩的防線是網路：Agent 階段只放行該家 harness 與題目需要的主機，驗收前移除憑證。DNS 夾帶是已接受的殘餘風險。詳細規則見[認證與生命週期](SYSTEM_DESIGN.md#認證與生命週期)。
- 容器是安全邊界。三家兩模式都以同一個非 root 帳號執行，容器禁止升權。Codex 在容器內無法建立自己的 sandbox，兩模式都以 full access 執行，Dry 不帶 `--worktree`，見 [Codex 以容器為邊界](SYSTEM_DESIGN.md#harbor-如何啟動兩種模式)。

第一版不新增第三組 Native Default、不做跨模型排行榜、不依靠額外付費的 LLM judge，也不自動發布報告或上傳 Harbor Hub。

## 驗收條件

| 編號 | 可觀察的結果 |
| --- | --- |
| E1 | 從乾淨 checkout 可分別安裝兩個 uv 專案，離線測試不需登入。只安裝 Drydock 不會帶入 Harbor。 |
| E2 | 固定題單含 5 題 HumanEval 和 10 題 Terminal-Bench 2.1，完整計畫為 45 對。可縮小到單一配對，預覽不耗額度。 |
| E3 | 每份 Runtime 以假憑證跑一次邊界檢查並記錄：Agent 無法升權、連不到 allowed_hosts 以外的主機（含設定封包 mark 與偽造 SNI）、刻意外洩的假值會被抓到、成功、失敗、逾時、取消後都能清理且映像與可寫層無殘留。每輪核對非 root、`no-new-privileges`、allowlist、tmpfs 家目錄、沒有 bind mount，驗收前已結束 Agent 程序並刪除家目錄，Harbor 複製出的 trial 目錄無憑證。 |
| E4 | 三家各記錄 Native 與 Dry 的登入、更新與再次啟動結果。無法安全登入者明列受阻原因，不進行該家的模型測試。 |
| E5 | 至少一個支援的 harness 完成真實 Terminal-Bench 配對與 HumanEval 配對，原題驗收可讀取產物，兩邊都取得時間及用量或明確的缺值原因。 |
| E6 | 固定輸入涵蓋省時、退步、零分母、部分缺值、單邊失敗、逾時與快取。可從 SQLite 離線重算相同報告，且不顯示密鑰或完整聊天內容。 |
| E7 | 中斷後不重複執行完成項目。重跑另存紀錄，設定變更不會混入舊配對。 |
| E8 | 每家、每個題庫都列出結果或受阻項目、實際執行數與限制。受阻項目不標為通過，未完成的配對不產生節省率。 |
| E9 | 同一配對的 Task 和 Runtime digest 各自一致，容器 ID 不同。核對唯讀 image mount、平台、版本及原題語意。缺少支援或掛載錯誤時不啟動模型。 |
| E10 | 兩槽支援同對並行、動態跨題補位及不支援並行時的降載。多容器、跨程序、限流與中斷時不超額或重送。記錄實際重疊負載，循序與並行分開統計。 |
