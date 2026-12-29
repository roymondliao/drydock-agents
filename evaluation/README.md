# Native vs Dry Mode Evaluation

同一個 repo 內的獨立 uv 子專案，使用自己的 `pyproject.toml`、`uv.lock` 和 `.venv`。以指定 revision 的 Drydock 當作被測工具。評測的 Python 依賴、任務清單、Harbor adapter、逐次結果及報告均留在這個目錄。Drydock 不新增 benchmark 子命令、MCP 工具或 runtime 依賴。

## 目前可執行的離線驗證

從 repo 根目錄開始，安裝依賴時需連網。下列測試不啟動 Docker，不需要模型登入。

```sh
uv sync --locked
cd evaluation
uv sync --locked
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked pytest -q tests/unit/test_smoke.py
```

[接線測試](tests/unit/test_smoke.py) 透過 Harbor 0.29.0 的 AgentFactory 動態載入 [DryModeAgent](src/drydock_eval/agent.py)。測試以本機替身實作 sandbox 的 exec，只允許固定測試內容。以 [CLI 測試入口](../tests/fixtures/cli_entry.py) 將 OS 帳號目錄指定到暫存位置，PATH 只含 dry-worker 包裝和模擬 Claude。驗證實際的 CLI 解析、Runner、Claude 的 safe mode、題目目錄寫入和 AgentContext 用量。模擬輸入為 11 個一般、2 個寫入快取、3 個讀取快取的 tokens，應回傳輸入 16、快取讀取 3、輸出 7。這些數字不代表效能。不可用這個本機替身執行公開題目。

## 離線操作

以下指令從 evaluation/ 執行。首次安裝後可加 uv 的 --offline 選項。`plan` 只讀 [固定題單](manifests/README.md) 和本地紀錄。第 3 行使用本地假 Claude 實際呼叫兩種入口，第 4 行以合成資料演練全部排程及統計。兩者均無法衡量模型表現。

```sh
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked pytest -q
uv run --locked python -m drydock_eval plan --campaign demo
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked python -m drydock_eval run --fixture --campaign smoke
uv run --locked python -m drydock_eval run --fixture --campaign demo --all-selected
uv run --locked python -m drydock_eval report --campaign demo
```

執行資料集中於 `.eval-run/`（`0700`），租約在 `leases/`，暫存 trial 在 `trials/`，下載的原題在 `sources/`。預約前若 Docker 有 `drydock.smoke` 標籤容器（含已停止者）不屬於本 checkout 執行中的批次，即停止派工並回報 `Capacity unavailable or cleanup pending`。批次資料在 `.eval-run/results/<campaign>/`。使用 `--suite terminal-bench-2.1 --task cancel-async-tasks --harness claude` 取代 `--all-selected` 可先選一對。用原命令加 `--resume` 接續未啟動項目。指定 `--rerun <pair_id> --mode dry` 另存額外嘗試，主報告仍使用首次資料。單對本機 smoke 只支援新批次。

## 無憑證 Docker 驗收

從 evaluation/ 執行。兩個題庫都用 `smoke --docker` 啟動替身。下載、建置、TLS 探測和原題 verifier 需要網路。兩模式依題序逐一執行，分別產生新容器。每次最多有 main 和 Harbor egress sidecar。只有 image store 支援 containerd 且 Compose 支援 image mount 時才可執行。

```sh
export LITELLM_LOCAL_MODEL_COST_MAP=True
sources=.eval-run/sources
uv run --locked harbor download terminal-bench/terminal-bench-2-1@5 -o "$sources"
runtime=$(bash sandbox/build.sh amd64 | tail -1)
arm=$(bash sandbox/build.sh arm64 | tail -1)
docker image inspect "$runtime" "$arm" --format '{{.Architecture}} {{.RepoDigests}}'
for t in cancel-async-tasks circuit-fibsqrt distribution-search large-scale-text-editing log-summary-date-ranges \
    multi-source-data-merger polyglot-c-py polyglot-rust-c regex-chess regex-log; do
    docker pull --platform linux/amd64 "alexgshaw/$t:20251031"
done
smoke_pair() {
    uv run --locked python -m drydock_eval smoke --docker --runtime "$runtime" \
        --task "$1" --source "$sources/terminal-bench-2-1/$1" --harness "$2" "${@:3}"
}
smoke_pair cancel-async-tasks claude --wiring
smoke_pair cancel-async-tasks claude
smoke_pair regex-log codex
smoke_pair multi-source-data-merger agy
```

建置使用固定 digest 的 uv，從 repo 根目錄的 uv.lock 匯出非開發相依套件並核對雜湊，再以 --no-deps 安裝 wheel。每次都執行 docker build，沿用 Docker 快取。Runtime 標籤為 `drydock-eval:<evaluation 版本>-<arch>`。`init` 預設使用 amd64。`smoke` 和 `run --live` 省略 `--runtime` 時依題單平台選用目前版本的標籤。邊界紀錄、配對與結果使用解析後的不可變 digest。官方題目不跑 `harbor lint`，派工前只核對內容與題單記錄的版本相同。

**變更 `sandbox/` 內的 Runtime 檔案後，請重新執行上方 `bash sandbox/build.sh amd64` 或對應平台的建置命令，並使用新映像。** 預檢依 `versions.json` 核對 CLI 版本，每筆結果記錄 Runtime digest。執行時不比對 repo 檔案與映像內副本的位元組。若本機缺少題目映像，依錯誤提示執行 `docker pull --platform <platform> <image>`。

**每輪檢查**。每對只預檢一次 CLI 與掛載相容性。每次 Trial 以 Harbor 設定核對 agent 帳號與階段網路政策，以 Docker 標籤取得容器 ID，透過 docker inspect 檢查 Task 映像、Runtime image mount 的 Name 與 RW=false、no-new-privileges、沒有額外 capability、sidecar 網路、可執行的 0700 家目錄 tmpfs 和沒有 bind mount。Harbor 0.29.0 維持 auto_mounting=False。兩模式在 Harbor 恢復原題網路前結束 agent 程序、清空 /home/agent 並確認程序已消失。一般替身與接線不需要邊界紀錄，也不執行升權、網路或映像殘留探測。

**結果下載與掃描**。計時器透過 stdout 回報。Harbor 0.29.0 以 `fnmatch` 比對相對路徑，`*` 也匹配 `/`，因此 agent 的 `exclude_logs=["*"]` 排除所有檔案。Verifier 的 `include_logs=["reward.txt", "reward.json", "ctrf.json"]` 只保留根目錄的三個檔名，Harbor 另以 `protect` 保留兩個 reward 檔。v1 題目維持 `artifacts = []`。容器回收後一次掃描整個 Host trial 目錄，包含 verifier 回傳檔及 Harbor 寫出的 `result.json`、`exception.txt`、`trial.log`、`config.json`，涵蓋失敗時可能記錄的命令輸出。

**失敗 trial 的本機除錯**。驗收正常完成時，不論 reward 為 1、0 或部分分數，皆掃描後刪除。Harbor 例外、agent 出錯或逾時、未產生 reward 或取消時，掃描通過的 trial 會移到 `.eval-run/retained-trials/<trial_name>/`，父目錄與 trial 目錄權限皆為 `0700`。結果或錯誤輸出以 `retained_trial` 顯示路徑。掃描失敗時刪除並回報 `blocked:credential_isolation`，一次性邊界檢查的預期故障也不留存。日誌可能包含 agent 輸出，只供本機查看，不納入報告或匯出。保留目錄不參與進度判斷，`--recover` 會忽略它，可隨時手動刪除。

接線題只使用獨立的 marker verifier，無憑證，預期兩筆 reward=1。原題沿用官方評分，替身只交付 /app/.delivery-marker，reward=0 也可完成。兩筆應有不同 container_id、相同 task/image/runtime、rw=false。startup 與 capability 僅代表啟動與產品偵測。實際執行由 tmpfs 內的替身回覆，Dry 經 dry-worker。Codex 兩模式以容器隔離，Dry 不帶 --worktree。每題採非 root 帳號，結果與官方 root 環境可能不同。

**一次性邊界驗證**。沿用上方建置及下載結果，每個 Runtime 和平台執行一次。只有本命令會做主動探測，全部使用假資料，預設選用 Claude 替身。

```bash
uv run --locked python -m drydock_eval smoke --docker --boundary \
    --runtime "$runtime" --task cancel-async-tasks \
    --source "$sources/terminal-bench-2-1/cancel-async-tasks"
```

依序建立獨立 Trial，涵蓋正常、可寫層外洩、Host 輸出外洩、錯誤、逾時與模擬取消。正常案例檢查 sudo、setuid、封包 mark、未列主機、偽造 SNI，以及映像、可寫層與日誌。TLS 使用 Runtime 的 certifi，以 example.com 作對照。兩個反例分別在容器 `/tmp` 與 Host trial 目錄直接寫入假值，驗證可寫層與 Host 掃描都能抓到殘留。預期每個案例印出 boundary passed，最後回傳 passed=true。

全部通過才寫入被忽略的 `.eval-run/boundary/`。Runtime digest、平台、Harbor 或 Docker Engine 版本、安全設定指紋變動時須重跑。live 使用紀錄中的不可變 Runtime 引用，缺少匹配紀錄時回報 blocked:credential_isolation。通過仍須滿足訂閱與正式主機清單等條件，目前支援 Claude Code、Codex 與 agy 各自依序執行選定的題目，須經授權。

預檢失敗且尚未派工時會釋放租約。派工中斷或失敗後用 `uv run --locked python -m drydock_eval smoke --docker --recover` 回收已退出程序留下的容器、sidecar 和暫存區。還有其他批次執行時會拒絕回收。檢查失敗會保留租約，禁止全域 prune。

## HumanEval 題目準備與驗收

從 `evaluation/` 執行。先把[固定版本的壓縮檔](https://raw.githubusercontent.com/openai/human-eval/b9453e8f1865df0a0057a1383767caa400acfbcf/data/HumanEval.jsonl.gz) 存到 `.eval-run/sources/humaneval/HumanEval.jsonl.gz`。轉換器會核對 SHA-256，只產生題單內的五題並列印雜湊。輸出目錄必須尚未存在。已有相同版本的題目時可跳過轉換。

```sh
he=.eval-run/sources/humaneval
uv run --locked python adapters/humaneval/run_adapter.py --source "$he/HumanEval.jsonl.gz" --output "$he/tasks"
for task in "$he"/tasks/humaneval-*; do
    uv run --locked harbor lint "$task"
done
docker build --platform linux/arm64 -t drydock-eval-humaneval:1 "$he/tasks/humaneval-0/environment"
bash sandbox/build.sh arm64
task="$he/tasks/humaneval-0"
uv run --locked python -m drydock_eval smoke --docker --task HumanEval/0 --source "$task" --harness claude --wiring
uv run --locked python -m drydock_eval smoke --docker --task HumanEval/0 --source "$task" --harness claude
uv run --locked python -m drydock_eval smoke --docker --task HumanEval/0 --source "$task" --boundary
```

`harbor lint` 檢查題目寫法，只用在自己轉換的題目，轉換後執行一次即可。五題共用題目映像。建置內容只有 `environment/`。Harbor 在 agent 清理後才放入測試，並在同一容器評分，所以範本只略過 `shared-verifier` 檢查。參考解只供容器內的 oracle 使用。禁止在主機執行模型答案。

答案須為 `/app/completion.py`，以 UTF-8 原樣接在 prompt 後，最多 1 MiB。評分程序以非 root 身分執行，限時 10 秒。缺檔、連結、格式錯誤、答錯、提前退出或逾時得 0，評分器故障則不寫分數。arm64 邊界檢查六項通過並取得授權後，可在下方單對指令使用 `--suite humaneval --task HumanEval/0 --source "$task"`。

## 評測專用認證

**三家都由使用者執行 `init` 登入，真實評測須先取得授權。** 離線測試使用模擬 harness。直接啟動 Harbor 會略過評測端的認證與資源檢查。

Host 以 `~/.drydock-eval/<backend>/` 管理評測專用登入，與日常及 `~/.drydock-agents/` 的派工資料分開。Native 和 Dry 使用同一帳號與認證來源，各自在乾淨的容器執行。容器內的 Drydock 仍依 [OS 帳號](../src/drydock_agents/core/profiles.py) 尋找專用 profile，無須修改產品的環境過濾規則。

| Harness | 優先驗證的方式 | 暫停條件 |
| --- | --- | --- |
| Claude Code | 使用下方的 `init` 完成訂閱登入。只在執行時交付給需要的程序，另驗證 Dry Mode 使用的專用登入。 | Drydock 會移除外部 `CLAUDE_CODE_OAUTH_TOKEN`。若任一組無法確認訂閱登入，暫停該配對。 |
| Codex | 將評測用 `auth.json` 唯讀掛載。若沿用 Harbor 0.29.0 內建上傳流程，先驗證上傳目的地及更新位置都在 tmpfs。 | 只有 `/tmp` 路徑名稱不足以證明使用 tmpfs。若需更新但無法安全延續登入，停止並要求重新授權。 |
| agy | 優先在獨立的 Linux 登入容器完成一次授權，僅將必要登入狀態保存到外部專用儲存。測試時以唯讀方式提供。 | 若依賴不可攜的 keyring，不匯出主機鑰匙圈，也不將已登入容器製成映像。 |

### 手動登入與確認 Claude Code 訂閱

請由使用者在 `evaluation/` 執行，請先建置 Runtime。

```sh
uv run --locked python -m drydock_eval init --harness claude
uv run --locked python -m drydock_eval init --harness claude --check
```

第一行在一次性互動容器啟動 OAuth。容器無法開啟瀏覽器，請在本機瀏覽器開啟畫面上的網址完成授權，再將頁面顯示的授權碼貼到 `Paste code here if prompted >`。登入資料保存在 `~/.drydock-eval/claude/`，該目錄與 `~/.drydock-eval/` 權限均為 `0700`。登入後會執行一次第二行的檢查。

第二行可單獨執行。新容器唯讀掛入登入目錄，複製到 tmpfs 後查詢狀態，不寫回主機。狀態只顯示是否登入、登入方式、API 提供者及可取得的訂閱類型，不顯示 email。請自行判斷結果是否正確。兩個指令都不派送模型任務。

Codex 與 agy 使用相同的指令，把 `claude` 換成 `codex` 或 `agy`：

| | 登入時的操作 | Host 保存的檔案 | `--check` 通過時的輸出 |
| --- | --- | --- | --- |
| Codex | 瀏覽器會自動開啟，登入 ChatGPT 並同意授權 | `~/.drydock-eval/codex/auth.json` | `{"loggedIn": true, "authMethod": "ChatGPT"}` |
| agy | 在瀏覽器登入 Google，把授權碼貼回終端機，再輸入方案編號 | `~/.drydock-eval/agy/` 內的 `antigravity-oauth-token-unified` 與 `antigravity-oauth-token-unified-session` | `{"loggedIn": true}` |

Codex 使用 Host 已安裝的 `codex`，以暫時的 `CODEX_HOME` 登入，不會讀取或改動 `~/.codex`，也不需要在帳號啟用裝置代碼登入。agy 在容器內的 tmpfs 登入。兩家都只有上表的檔案會存到 Host。Codex 的檢查只讀取本機檔案；agy 的檢查會連線向 Google 確認。

### 評測結束後撤銷登入

只刪除 `~/.drydock-eval/` 的檔案，不會讓已發出的登入失效。撤銷由使用者操作：

- **Claude Code**：在 claude.ai 的 Settings > Account >「Where you're logged in」登出評測用的那一筆（[官方說明](https://support.claude.com/en/articles/10310342-how-do-i-log-out-of-all-active-sessions)）。
- **Codex**：[官方文件](https://learn.chatgpt.com/docs/auth)只說明 `codex logout` 會清除登入。有[使用者回報](https://github.com/openai/codex/issues/22577)它會讓其他機器的 Codex 也登出，執行前先確認能接受重新登入。
- **agy**：[官方文件](https://antigravity.google/docs/cli/reference/)的 `agy logout` 只清除本機登入。Google 端須到帳戶的第三方連結頁面移除 Antigravity，這會連同日常使用的 agy 一起撤銷。這項取自社群說明，尚未實測。

撤銷後再刪除 `~/.drydock-eval/` 對應的資料夾。

### 單對驗證

取得授權並通過上述邊界驗證後，指定模型與題號執行。`--source` 只供單題覆寫預設目錄。`--effort` 為選填，兩模式使用同一個值；省略時兩模式都維持 CLI 預設。`$sources` 是前面 `harbor download` 的輸出目錄。此命令會消耗訂閱額度，依序執行 Native 與 Dry，不重試。`doctor --harness claude` 只檢查本機條件。Codex 與 agy 把 `--harness`、`--model` 與 `--campaign` 換成對應的值。

```sh
uv run --locked python -m drydock_eval run --live --suite terminal-bench-2.1 --task polyglot-c-py --harness claude --source "$sources/terminal-bench-2-1/polyglot-c-py" --model "$model" --effort "$effort" --campaign claude-first
```

### 依序執行批次與續跑

從 `evaluation/` 執行。先取得授權並確認訂閱額度。更新 `sandbox/measure.py` 後須重建 amd64 和 arm64 的 Runtime，並重跑兩個平台的邊界檢查。備妥十題 Terminal-Bench 的映像與 HumanEval 的共用映像。題目依題單的 `path` 從 `.eval-run/sources/terminal-bench-2-1/` 和 `.eval-run/sources/humaneval/tasks/` 讀取，例如 `HumanEval/0` 對應 `humaneval-0/`。

每批指定一家和一個模型。下方第一行跑十五題，共三十次。只跑一個題庫時，在首次執行與續跑都加上 `--suite humaneval` 或 `--suite terminal-bench-2.1`。第二行只在需要續跑時執行。

```sh
uv run --locked python -m drydock_eval run --live --harness claude --model "$model" --campaign claude-batch --all-selected
uv run --locked python -m drydock_eval run --live --harness claude --model "$model" --campaign claude-batch --all-selected --resume
```

不同 harness 的批次可以在兩個終端機同時執行，全機最多兩批；同一個 harness 一次只能一批。同時執行會共用 CPU 與網路，報告以 `overlap=<harness>` 標示受影響的結果。Docker 檢查（`smoke`）與 live 批次不能同時執行。

送出第一個請求前會檢查所有選題，一次列出問題。每題兩個模式接連執行，題庫內奇數題先跑 Native，偶數題先跑 Dry。每次完成都更新報告。答錯、逾時或單次執行失敗會繼續。額度不足、登入失效、憑證掃描或清理失敗會停止。按一次 Ctrl+C 會等當次驗收和存檔完成，第二次才取消。若仍有容器或租約，先依上方說明回收。

續跑須維持原選題、題單、執行工具、模型、effort、CLI 版本與映像。已送出卻沒有結果的項目標成 `unknown`，不重送。只有 `rate_limited` 和 `login_unavailable` 會用新序號重試，原紀錄保留。主報告採第一筆不屬於這兩種原因的結果，若尚無這種結果則顯示最近一次中斷。其他嘗試列在附錄。

### 每次執行的安全條件

1. **建置**。映像只含工具與題目環境。禁止把真實憑證放入建置內容、映像層、啟動參數或持久化環境設定。不得對含登入狀態的容器執行 commit。
2. **啟動**。只提供當次 harness 需要的憑證。檔案來源唯讀，若工具需要寫入則用每次獨立的 [tmpfs](https://docs.docker.com/engine/storage/tmpfs/)。檢查執行帳號、掛載、實際寫入位置及主機 swap 風險。禁止自動切換到付費 API。
3. **執行**。唯讀掛載仍可被讀取。先確認題目程式無法讀取或外傳憑證，驗證器不取得憑證。若任務與 harness 共用可讀取憑證的身分且無額外隔離，僅執行無密鑰測試。每個認證來源一次只執行一個 trial。harness 在容器內更新 token 後，只將檢查通過的登入檔寫回 Host 的 `~/.drydock-eval/<backend>/`，其他檔案不寫回。
4. **收尾**。成功、失敗、逾時與中斷都要移除容器及臨時資源。[停止容器仍會保留可寫層](https://docs.docker.com/reference/cli/docker/container/run/#clean-up---rm)。禁止收集認證目錄、原始環境與含密鑰的日誌或產物。

首次 Docker 驗收使用唯一的假憑證字串，檢查 Host 來源未變、一般可寫層與匯出的日誌及產物無該字串、失敗及取消後沒有殘留資源。再以可信任的最小環境逐家驗證登入、更新及下一次啟動。每家都要記錄 Native 和 Dry 的結果，無法確認時標記受阻。

### 合併報告與匯出

每家各跑一個批次，再合併成一份報告。只讀取已保存的結果，不補跑、不連網。省略 `--output` 時輸出到終端機，`--format` 可為 `markdown`（預設）、`json` 或 `csv`。

```sh
uv run --locked python -m drydock_eval report --campaign claude-batch --campaign codex-batch --output report.md
uv run --locked python -m drydock_eval report --campaign claude-batch --campaign codex-batch --format csv --output trials.csv
```

沒有批次的 harness 會列為 `Pending`，補跑後重新執行即可。評測版本或題單不同，或同一家的同一題庫出現在兩個批次時，拒絕合併。只指定一個 `--campaign` 且不帶其他選項時，重建該批次目錄內的 `report.md`。

## 在 Harbor 中指定 Dry Mode

首題由評測端將**指向衍生映像的本地單題副本**交給 Harbor，依 [Custom agents](https://docs.harborframework.com/agents/custom-agents) 指定 `drydock_eval.agent:DryModeAgent`、backend、容器內 worktree 和已映射的模型。直接指定上游 dataset 和題號會選到原始環境，無法保證使用已準備的映像。正式入口與檢查順序見 [LLD](../changes/20261217_native_vs_dry_mode/LLD.md)。

Host 的 uv 只安裝評測工具。Terminal-Bench 由容器內共用 Runtime 執行，原題 verifier 決定 reward。

## 第一版範圍

| 題庫 | 題數 | 評分 |
| --- | ---: | --- |
| [HumanEval](https://github.com/openai/human-eval) | 5 | 保留原始函式提示與測試。每次產生一份 completion，在無憑證、無外網的隔離程序執行官方測試。 |
| [Terminal-Bench 2.1](https://hub.harborframework.com/orgs/terminal-bench/datasets/terminal-bench-2-1/5/readme) | 10 | 透過 Harbor 執行原題與原生 verifier。固定資料集版本，記錄每題 revision。 |

三家 harness 分別為 Claude Code、Codex、agy。每題各做一次 Native 和一次 Dry，共 15 × 2 × 3 = 90 次任務執行。一次任務可能發出多次模型請求。第一版不自動重試，重跑另記。這是小樣本配對比較，不報為完整題庫或官方排行榜成績。

事先固定題號、選題方法與排除原因。優先挑選 CPU 可跑、不需額外付費服務、可在指定資源內完成的原題。題目若需要無法提供的權限或不相容的環境，列出受阻原因。禁止根據效果替換題目。HumanEval 與 Terminal-Bench 分開統計。

## 映像與執行順序

第一版採用[共用 Runtime Image 唯讀掛載](../changes/20261217_native_vs_dry_mode/SYSTEM_DESIGN.md#共用-runtime-image-mount)。Terminal-Bench 沿用原題官方映像，每對共用相同的 Task 與 Runtime digest，容器逐次重建。同一批一次只執行一個 trial。

依題單順序執行，同一題的兩個模式接連執行，先後逐題交替。同時執行的限制見[排程設計](../changes/20261217_native_vs_dry_mode/SYSTEM_DESIGN.md#以題目與模式排程)。每次完成即保存並更新報告。

## Harbor 如何呼叫 Drydock

以獨立 uv 專案鎖定 Harbor 及 adapter 版本。Host 的 Harbor 透過 [Custom agents](https://docs.harborframework.com/agents/custom-agents) 載入本專案的 BaseInstalledAgent 子類。安裝與執行分離。Host 端可透過 uv 安裝 Harbor，task sandbox 內另需可執行的 harness 及相容版本的 dry-worker。安裝 host 工具不會自動安裝到 sandbox。

1. 每題每種模式從相同乾淨映像啟動獨立環境。安裝兩組共用的原生 CLI、Drydock 和計時器，記錄版本。原題環境無法安全安裝工具時先列為不相容。
2. 在 agent 身分下執行。Native 直接使用各家非互動介面，Dry 透過既有 dry-worker start，指定 backend、JSON 輸出及容器內的任務根目錄作為 --worktree。原題內容透過 stdin 或資料檔送入，不拼接 shell。兩組收到相同的任務路徑與交付要求，保留工具本身的封裝差異。
3. --worktree 授予存取，不會切換 Drydock 的起始 cwd。驗證兩組都能讀取原題、在指定路徑寫入產物、執行必要命令並由 verifier 取得產物。不可只讀取乾淨副本就當作完成，不能把參考解或驗證腳本交給 agent。
4. 程序退出後收集計時、退出碼及標準化用量，將必要數值交給 Harbor 的 AgentContext 和本地報告。執行原生 verifier，獨立記錄分數與驗證時間。HumanEval 和 Terminal-Bench 都透過 Harbor Trial 執行。
5. 首次只選一題一家，兩模式依序執行，只用訂閱登入。禁止掛載整個主機家目錄或複製日常憑證到映像和日誌。若某家登入無法隔離、會自動改走付費 API，或必須放寬工具權限，停止該組並記錄原因。

## 比較與報告

固定 harness 與模型版本、推理強度、權限、工作目錄初始內容、資源與逾時。記錄原生組的規則、skills、MCP、plugins 與實際可辨識的載入差異。每次全新 session，按題號交替 Native 先行與 Dry 先行。

- 用 sandbox 內同一單調時鐘，從啟動被測命令前到程序結束、完整輸出收妥。含 Drydock 的預檢及結果處理。環境建置、登入與 verifier 另計。
- 記錄輸入、快取讀取、未快取輸入、輸出、總 tokens。快取讀取已含於正規化後的輸入。未快取輸入為輸入減快取讀取，總量為輸入加輸出。記錄原生欄位來源。只在全新單輪時採用 session 累計值，agy 推定欄位須註明。缺值為 N/A。工具呼叫數與原生回報費用可選，不能換算成訂閱扣額。
- 各家、各題庫分列通過率、逾時、環境失敗與未執行數。只有同題雙方通過且該指標可用的配對進入比較。主要看通過率、未快取輸入 tokens、輸出 tokens 與時間，各列兩側總和與差異 %；快取讀取、輸入與總量只供參考。差異為 (Dry − Native) / Native，負值表示 Dry 用得較少，零分母標 n/a。
- 逐次結果以 JSON 保存，Markdown 摘要可離線重算。用題庫版本、題號、harness、模式和設定指紋辨識完成紀錄，支援中斷後繼續。不要把密鑰、完整對話或登入資料寫入報告。
