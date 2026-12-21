# 評測驗證紀錄與後續順序

[需求與驗收編號](README.md#驗收條件) · [系統設計](SYSTEM_DESIGN.md) · [現有 PoC](../../evaluation/README.md)

## 2026-12-21 實作驗收

以下是本機工作樹在設計提交 0ea5b1f 之後的結果。重播見 [離線操作](../../evaluation/README.md#離線操作)、[Docker 驗收](../../evaluation/README.md#無憑證-docker-驗收)。以下數據均不涉及正式模型。

| 任務 | 已核對 | 尚缺的證據 |
| --- | --- | --- |
| TASK-001、002 | 將 HEAD 與未提交的 evaluation 檔案匯入獨立暫存目錄，兩個 uv sync --locked --offline 通過。產品依賴樹不含 Harbor。核對官方 10 題來源及 tests 子樹、5 題原始資料與測試。預覽 45 對，模擬完整 90 筆後新增 0。 | 程式碼提交後仍須從該 revision 重播。 |
| TASK-003 | ARM64 主機以 amd64 執行 cancel-async-tasks。兩個不同容器以同一映像 f772ad088823 啟動。Harbor 原 verifier 兩次皆回報 reward 0，符合只寫入標記的預期。 | 目前只建置首題假 Claude。未驗證所有題目映像、正式工具與全生命週期清理。 |
| TASK-004 | HumanEval/0 兩模式在映像 ccb1c33d7d78 生成無效答案，均未通過。另以獨立 verifier 測原參考答案通過、錯誤答案失敗、無限迴圈逾時與回收。 | 未使用正式模型。 |
| TASK-005 | 手動時鐘驗證補位、來源互斥及限流零重試。跨程序爭用同來源被拒。CLI 驗證單對、續跑、追加 #2、拒絕漂移及未知狀態。 | Docker 仍限單對。跨程序 CPU、記憶體、磁碟聯合預留、異常租約自動盤點及真實多容器峰值尚未完成。 |
| TASK-006 至 008 | 三家各有替身證據檢查與用量測試。兩個 Docker 映像以隨機假值驗證唯讀掛載不可寫，但相同身分的子程序可讀。 | E3 未放行。E4、E5 受阻。未接入 OAuth、更新、真實 harness 映像與模型。不得依替身結果放行。 |
| TASK-009 | 六組離線報告、中位數、分母、缺值、額外嘗試和穩定重建皆經測試。四筆 Docker 紀錄皆 failed_verification，未計入效能改善。 | E8 正式覆蓋待訂閱隔離及正式執行。 |

## 初始 PoC 紀錄

2026-12-21 在 macOS，Drydock 基準 `e6a7eb8` 與工作目錄中的 evaluation PoC，使用 Harbor 0.29.0。已有兩個 uv 環境時，在 repo 根目錄執行以下命令。首次安裝見[離線驗證說明](../../evaluation/README.md#目前可執行的離線驗證)。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True .venv/bin/python smoke.py
```

本次退出碼為 0。

```text
PASS: Harbor factory -> DryModeAgent -> Drydock CLI -> fixture -> task file + usage
```

| 項目 | 本次證據 | 尚不能證明 |
| --- | --- | --- |
| Harbor 接線 | [smoke.py](../../evaluation/smoke.py) 由 AgentFactory 動態載入 [DryModeAgent](../../evaluation/src/drydock_eval/agent.py)，呼叫 install 和 run | Docker 實際安裝、映像架構、Harbor 完整 trial 與官方 verifier |
| Drydock 派工 | 使用實際 CLI、Runner、Claude adapter，透過測試入口切換至暫存帳號。驗證特殊字元及換行可原樣傳入，工作目錄與指定交付位置分開 | 真實模型的工具授權、Codex 和 agy 任務交付、Native 對照組 |
| 用量 | [模擬 Claude](../../evaluation/smoke_harness.py) 回傳一般輸入 11、建立快取 2、讀取快取 3、輸出 7。AgentContext 收到輸入 16、快取讀取 3、輸出 7，來源為 round | 真實 token 用量、端到端時間、訂閱扣額或效能改善 |

此次沒有啟動 Docker、登入任何 harness、使用真實 OAuth 或執行正式題目。E1 目前有部分證據。E2–E10 仍待驗收。

## 驗證順序

這是正式放行順序。開發可先以替身交付各條路徑，見 [任務表](LLD.md#開發順序)。E5 需同一家取得兩個題庫的真實配對證據，全部受阻時維持未驗收。

| 階段 | 如何驗證 | 可進入下一步的條件 |
| --- | --- | --- |
| 1．離線與題單（E1、E2） | 從乾淨 checkout 分別安裝兩個專案。檢查產品依賴沒有 Harbor。鎖定公開題號和版本，產生全部、單一 harness、單一題目的計畫。 | 完整清單為 15 題、45 對，單題單家為 1 對。只產生計畫時沒有模型請求。 |
| 2．無憑證容器（E3、E9） | 先用 [Cookbook simple-task](https://github.com/harbor-framework/harbor-cookbook/tree/main/harbor_cookbook/recipes/simple-task) 或等效的無模型接線測試核對安裝、cwd、產物、verifier。再放入唯一假憑證，涵蓋正常、失敗、取消、逾時和重新啟動。 | Host 來源未改寫。任務程式及驗證器讀不到假憑證，映像、一般可寫層、日誌及產物無殘留。未清除的容器可辨識並回收。 |
| 3．逐家登入（E4） | 在可信任的最小環境分開驗證 Native、Dry 的訂閱來源、更新與下一個乾淨容器能否登入。先核對 Claude OAuth，再核對 Codex 認證檔及 agy Linux keyring。 | 只讓兩種模式都能確認訂閱且通過隔離測試的 harness 進入模型評測。其餘記錄受阻，不切換付費 API。 |
| 4．首組實測（E5） | 由正式題單挑一題 Terminal-Bench，單一支援的 harness 跑一對，再跑一題 HumanEval。核對同一計時邊界、官方驗收、用量來源及原始記錄。 | 能解釋各組結果、失敗與缺值。同一批次及設定可沿用。單槽試跑不能併入雙槽統計。 |
| 5．報告及恢復（E6、E7、E10） | 用固定 JSON 測試正負節省、零分母、快取、缺值、單邊失敗與逾時。模擬中斷、設定變更和明確重跑。 | 不呼叫模型就能重建報告，未明及已完成項目不自動重跑。可在前幾階段先以替身開發此部分。 |
| 6．其餘題目（E8） | 逐題執行其餘可用配對。依 harness 及題庫分列成果與受阻原因。 | 六個 harness × 題庫組合都有結果或可追溯的限制。報告如實標明覆蓋率。 |

## 映像與排程驗收案例

以下是待實作的驗收案例。先使用模擬時鐘、假認證來源和可控制完成順序的執行器。再用無密鑰 Docker 測試核對實際容器數、映像與回收行為。

| 案例 | 預期結果 |
| --- | --- |
| E9 映像共用 | 同題同家 Native、Dry 的最終 digest 相同，容器 ID 不同。第一輪寫入的檔案在第二輪看不到。核對原題 verifier、工作目錄及限制未變。 |
| E9 快取失效 | 改動工具版本、平台或 Drydock wheel 後，不可沿用舊快取鍵或將兩版本配成一對。缺少相容架構不得默默換用其他基底。 |
| E10 排程順序 | 3 題、3 家、2 模式產生 18 筆不重複工作。首題先 Claude Native、Codex Native，第二題先 Codex Dry、agy Dry，第三題先 agy Native、Claude Native。僅選第二題或中斷續跑仍保留原優先順序。 |
| E10 不等時補位 | 首題 Codex 比 Claude 早完成時立即補 agy Native。若 agy 也先結束，補 Codex Dry。此時 Claude Dry 仍須等待 Claude Native 回收。 |
| E10 容量與互斥 | 測試兩個單容器 trial、一個雙容器 trial 及超過容量的題目。多個程序同時請求同一家或同一認證別名時只有一方能啟動。含服務和 verifier 的活躍容器數始終不超過 2。 |
| E10 限流與恢復 | 注入限流後其他家仍完成，受影響的第二模式延後，當前題輸出部分報告。恢復不重送已啟動的請求。所有來源限流時可正常結束。 |
| E10 計時與彙總 | 並行上限改為 1 時無重疊，改為 2 時保存實際重疊與排隊時間。確認兩種設定的試次不配對、不合併計時中位數。 |

## 實作前要處理的差距

- [版本策略](../../src/drydock_agents/adapters/support.toml) 對 Codex 的 workspace access 目前只列 0.172、0.174，agy 列 1.5。預檢要確認容器內版本，不能把「CLI 已安裝」當作權限能力已支援。agy 另有 [Web hook 預檢](../../src/drydock_agents/adapters/agy/adapter.py)。
- 現有 PoC 只傳遞 model、backend、worktree，尚未核對兩組實際 effort、權限與模型映射。它記錄的 worker_elapsed_s 僅供診斷，不能直接拿來與另一組的 Harbor 總時間比較。
- 尚未確認哪種隔離方式能讓 harness 登入，同時讓題目程式無法讀取憑證。先以假資料驗證，若需不同執行身分或獨立執行環境，記錄對原題與公平性的影響。
- 各家模型與推理強度、每題資源預算及認證更新方式仍待確認。[LLD](LLD.md) 定義預定介面與驗收責任。操作前須確認對應任務已交付。
