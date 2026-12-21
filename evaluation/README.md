# Native vs Dry Mode Evaluation

同一個 repo 內的獨立 uv 子專案，使用自己的 `pyproject.toml`、`uv.lock` 和 `.venv`。以指定 revision 的 Drydock 當作被測工具。評測的 Python 依賴、任務清單、Harbor adapter、逐次結果及報告均留在這個目錄。Drydock 不新增 benchmark 子命令、MCP 工具或 runtime 依賴。

## 目前可執行的離線驗證

從 repo 根目錄開始，安裝依賴時需連網。下列測試不啟動 Docker，不需要模型登入。

```sh
uv sync --locked
cd evaluation
uv sync --locked
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked python smoke.py
```

[smoke.py](smoke.py) 透過 Harbor 0.29.0 的 AgentFactory 動態載入 [DryModeAgent](src/drydock_eval/agent.py)。測試以本機替身實作 sandbox 的 exec，只允許固定測試內容。以 [CLI 測試入口](../tests/fixtures/cli_entry.py) 將 OS 帳號目錄指定到暫存位置，PATH 只含 dry-worker 包裝和模擬 Claude。驗證實際的 CLI 解析、Runner、Claude 的 safe mode、題目目錄寫入和 AgentContext 用量。模擬輸入為 11 個一般、2 個寫入快取、3 個讀取快取的 tokens，應回傳輸入 16、快取讀取 3、輸出 7。這些數字不代表效能。不可用這個本機替身執行公開題目。

## 離線操作

以下指令從 evaluation/ 執行。首次安裝後可加 uv 的 --offline 選項。`plan` 只讀 [固定題單](manifests/README.md) 和本地紀錄。第 3 行使用本地假 Claude 實際呼叫兩種入口，第 4 行以合成資料演練全部排程及統計。兩者均無法衡量模型表現。

```sh
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked python -m unittest discover -s checks -p 'check_*.py'
uv run --locked python -m drydock_eval plan --campaign demo
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked python -m drydock_eval run --fixture --campaign smoke
uv run --locked python -m drydock_eval run --fixture --campaign demo --all-selected
uv run --locked python -m drydock_eval report --campaign demo
```

批次資料在 `results/<campaign>/`。使用 `--suite terminal --task cancel-async-tasks --harness claude` 取代 `--all-selected` 可先選一對。用原命令加 `--resume` 接續未啟動項目。指定 `--rerun <pair_id> --mode dry` 另存額外嘗試，主報告仍使用首次資料。單對本機 smoke 只支援新批次。

## 無憑證 Docker 驗收

目前提供首題 Terminal-Bench 與 HumanEval 的假 Claude。兩邊刻意寫入無效答案，預期結果為 failed_verification。只在信任已核對的測試映像及公開題目來源時執行。建置與 Terminal-Bench 原 verifier 會連網。首題使用 amd64，本機需能執行該架構。HumanEval 的 agent 和 verifier 固定 arm64。

```sh
sources=$(mktemp -d)
uv run --locked harbor download terminal-bench/terminal-bench-2-1@5 -o "$sources"
git clone https://github.com/openai/human-eval.git "$sources/human-eval"
git -C "$sources/human-eval" checkout --detach b9453e8f1865df0a0057a1383767caa400acfbcf
bash sandbox/build.sh terminal
docker pull --platform linux/arm64 python@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7
bash sandbox/build.sh humaneval
export LITELLM_LOCAL_MODEL_COST_MAP=True
DOCKER_DEFAULT_PLATFORM=linux/amd64 uv run --locked python -m drydock_eval run --campaign pilot --sandbox --suite terminal --task cancel-async-tasks --harness claude --source "$sources/terminal-bench-2-1/cancel-async-tasks"
uv run --locked python -m drydock_eval run --campaign pilot --resume --sandbox --suite humaneval --task HumanEval/0 --harness claude --source "$sources/human-eval/data/HumanEval.jsonl.gz"
uv run --locked python -m checks.probe_isolation
```

最後一行只產生隨機假值。兩張測試映像目前均顯示同 UID 子程序能讀取唯讀掛載。`doctor --harness claude` 等預檢回傳 3，`run --live` 只記錄受阻，不接受登入資料。不可把真實認證掛入這些容器。若異常中斷，先確認 Docker 殘留與 `~/.drydock-eval/state/leases/` 的保留紀錄，未確認清理前不能自動釋放。

## 評測專用認證

**設計已確認，尚未接入真實憑證。** 目前的離線測試使用模擬 harness。直接啟動 Harbor 會略過評測端的認證與資源檢查。

Host 以 `~/.drydock-eval/<backend>/` 管理評測專用登入，與日常及 `~/.drydock-agents/` 的派工資料分開。Native 和 Dry 使用同一帳號與認證來源，各自在乾淨的容器執行。容器內的 Drydock 仍依 [OS 帳號](../src/drydock_agents/core/profiles.py) 尋找專用 profile，無須修改產品的環境過濾規則。

| Harness | 優先驗證的方式 | 暫停條件 |
| --- | --- | --- |
| Claude Code | 評估 Harbor 的 OAuth 支援。只在執行時交付給需要的程序，另驗證 Dry Mode 使用的專用登入。 | Drydock 會移除外部 `CLAUDE_CODE_OAUTH_TOKEN`。若任一組無法確認訂閱登入，暫停該配對。 |
| Codex | 將評測用 `auth.json` 唯讀掛載。若沿用 Harbor 0.29.0 內建上傳流程，先驗證上傳目的地及更新位置都在 tmpfs。 | 只有 `/tmp` 路徑名稱不足以證明使用 tmpfs。若需更新但無法安全延續登入，停止並要求重新授權。 |
| agy | 優先在獨立的 Linux 登入容器完成一次授權，僅將必要登入狀態保存到外部專用儲存。測試時以唯讀方式提供。 | 若依賴不可攜的 keyring，不匯出主機鑰匙圈，也不將已登入容器製成映像。 |

### 每次執行的安全條件

1. **建置**。映像只含工具與題目環境。禁止把真實憑證放入建置內容、映像層、啟動參數或持久化環境設定。不得對含登入狀態的容器執行 commit。
2. **啟動**。只提供當次 harness 需要的憑證。檔案來源唯讀，若工具需要寫入則用每次獨立的 [tmpfs](https://docs.docker.com/engine/storage/tmpfs/)。檢查執行帳號、掛載、實際寫入位置及主機 swap 風險。禁止自動切換到付費 API。
3. **執行**。唯讀掛載仍可被讀取。先確認題目程式無法讀取或外傳憑證，驗證器不取得憑證。若任務與 harness 共用可讀取憑證的身分且無額外隔離，僅執行無密鑰測試。每個認證來源一次只執行一個 trial，不自動將容器修改過的檔案寫回 Host。
4. **收尾**。成功、失敗、逾時與中斷都要移除容器及臨時資源。[停止容器仍會保留可寫層](https://docs.docker.com/reference/cli/docker/container/run/#clean-up---rm)。禁止收集認證目錄、原始環境與含密鑰的日誌或產物。

首次 Docker 驗收使用唯一的假憑證字串，檢查 Host 來源未變、一般可寫層與匯出的日誌及產物無該字串、失敗及取消後沒有殘留資源。再以可信任的最小環境逐家驗證登入、更新及下一次啟動。每家都要記錄 Native 和 Dry 的結果，無法確認時標記受阻。

## 在 Harbor 中指定 Dry Mode

首題由評測端將**指向衍生映像的本地單題副本**交給 Harbor，依 [Custom agents](https://docs.harborframework.com/agents/custom-agents) 指定 `drydock_eval.agent:DryModeAgent`、backend、容器內 worktree 和已映射的模型。直接指定上游 dataset 和題號會選到原始環境，無法保證使用已準備的映像。正式入口與檢查順序見 [LLD](../changes/20261217_native_vs_dry_mode/LLD.md)。

Host 的 uv 只安裝評測工具。當前 adapter 的 install 僅檢查 sandbox 內的 dry-worker 和 harness 是否已在 PATH。原始題目映像若缺少工具，需先提供安裝步驟或衍生映像。使用者必須在隔離執行帳號下配置專用 profile，不能只覆寫 HOME，Drydock 依 OS 帳號定位 profile。未驗證訂閱認證前不要啟動付費模型。以原題 verifier 判定成功，CLI completed 只代表派工完成。

## 第一版範圍

| 題庫 | 題數 | 評分 |
| --- | ---: | --- |
| [HumanEval](https://github.com/openai/human-eval) | 5 | 保留原始函式提示與測試。每次產生一份 completion，在無憑證、無外網的隔離程序執行官方測試。 |
| [Terminal-Bench 2.1](https://hub.harborframework.com/orgs/terminal-bench/datasets/terminal-bench-2-1/5/readme) | 10 | 透過 Harbor 執行原題與原生 verifier。固定資料集版本，記錄每題 revision。 |

三家 harness 分別為 Claude Code、Codex、agy。每題各做一次 Native 和一次 Dry，共 15 × 2 × 3 = 90 次任務執行。一次任務可能發出多次模型請求。第一版不自動重試，重跑另記。這是小樣本配對比較，不報為完整題庫或官方排行榜成績。

事先固定題號、選題方法與排除原因。優先挑選 CPU 可跑、不需額外付費服務、可在指定資源內完成的原題。題目若需要無法提供的權限或不相容的環境，列出受阻原因。禁止根據效果替換題目。HumanEval 與 Terminal-Bench 分開統計。

## 映像與並行規劃

第一版採用 [Hybrid Image 與 Task-first 排程](../changes/20261217_native_vs_dry_mode/SYSTEM_DESIGN.md#以題目與模式排程)，離線支援完整排程，Docker 目前一次選一對。Terminal-Bench 以每題官方映像衍生各家執行環境，HumanEval 可跨題共用 Python 環境。每一對共用相同映像 digest，容器逐次重建。

以題目為主，按題序交替 Native／Dry 優先模式及輪替 harness 順序。本機最多兩個執行槽、兩個評測容器，另依資源降載。同一 harness 或認證來源一次一筆，其他家可動態補位。可調成單槽模式，兩種設定分開統計。每筆保存、每題彙整、每對比較。

## Harbor 如何呼叫 Drydock

以獨立 uv 專案鎖定 Harbor 及 adapter 版本。Host 的 Harbor 透過 [Custom agents](https://docs.harborframework.com/agents/custom-agents) 載入本專案的 BaseInstalledAgent 子類。安裝與執行分離。Host 端可透過 uv 安裝 Harbor，task sandbox 內另需可執行的 harness 及相容版本的 dry-worker。安裝 host 工具不會自動安裝到 sandbox。

1. 每題每種模式從相同乾淨映像啟動獨立環境。安裝兩組共用的原生 CLI、Drydock 和計時器，記錄版本。原題環境無法安全安裝工具時先列為不相容。
2. 在 agent 身分下執行。Native 直接使用各家非互動介面，Dry 透過既有 dry-worker start，指定 backend、JSON 輸出及容器內的任務根目錄作為 --worktree。原題內容透過 stdin 或資料檔送入，不拼接 shell。兩組收到相同的任務路徑與交付要求，保留工具本身的封裝差異。
3. --worktree 授予存取，不會切換 Drydock 的起始 cwd。驗證兩組都能讀取原題、在指定路徑寫入產物、執行必要命令並由 verifier 取得產物。不可只讀取乾淨副本就當作完成，不能把參考解或驗證腳本交給 agent。
4. 程序退出後收集計時、退出碼及標準化用量，將必要數值交給 Harbor 的 AgentContext 和本地報告。執行原生 verifier，獨立記錄分數與驗證時間。HumanEval 可先獨立跑同一對啟動器，使用原題評分，不需另造終端題。
5. 首次只選一題一家，兩模式依序執行，只用訂閱登入。若要沿用於雙槽報告，保留雙槽上限並記錄實際無重疊。禁止掛載整個主機家目錄或複製日常憑證到映像和日誌。若某家登入無法隔離、會自動改走付費 API，或必須放寬工具權限，停止該組並記錄原因。

## 比較與報告

固定 harness 與模型版本、推理強度、權限、工作目錄初始內容、資源與逾時。記錄原生組的規則、skills、MCP、plugins 與實際可辨識的載入差異。每次全新 session，按題號交替 Native 先行與 Dry 先行，記錄實際並行負載。

- 用 sandbox 內同一單調時鐘，從啟動被測命令前到程序結束、完整輸出收妥。含 Drydock 的預檢及結果處理。環境建置、登入與 verifier 另計。
- 記錄輸入、快取讀取、未快取輸入、輸出、總 tokens。快取讀取已含於正規化後的輸入。未快取輸入為輸入減快取讀取，總量為輸入加輸出。記錄原生欄位來源。只在全新單輪時採用 session 累計值，agy 推定欄位須註明。缺值為 N/A。工具呼叫數與原生回報費用可選，不能換算成訂閱扣額。
- 各家、各題庫分列通過率、逾時、環境失敗與未執行數。只有同題雙方通過且該指標可用的配對進入比較。逐題節省率為 (Native − Dry) / Native，零分母標 N/A。報告各組中位數、有效配對數與逐題節省率中位數，保留負值。
- 逐次結果以 JSON 保存，Markdown 摘要可離線重算。用題庫版本、題號、harness、模式和設定指紋辨識完成紀錄，支援中斷後繼續。不要把密鑰、完整對話或登入資料寫入報告。
