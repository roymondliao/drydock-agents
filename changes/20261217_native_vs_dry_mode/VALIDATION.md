# 評測驗證紀錄與後續順序

[需求與驗收編號](README.md#驗收條件) · [系統設計](SYSTEM_DESIGN.md) · [現有 PoC](../../evaluation/README.md)

## Runtime 掛載驗證

2026-12-22，macOS ARM64，Docker Desktop 切換至 containerd image store 後，`docker info` 顯示 `overlayfs` 與 `io.containerd.snapshotter.v1`。Docker Compose 5.8.1，Harbor 0.29.0，repo `7883f18`。兩次實驗都沒有使用 OAuth 或模型。這些是暫存 PoC，repo 內的舊版 Docker 測試仍使用 Hybrid Image。

1. **並行與唯讀**。兩個 Alpine 3.22 容器同時掛載同一份 BusyBox 1.37.0，均為 `Type=image`、`RW=false`。兩邊工具校驗值相同，寫入掛載點均失敗，各自可寫層的檔案互不可見。直接啟動失敗，使用掛載內自帶的 glibc loader 與函式庫後成功。此測試僅驗證共用機制，未證明 Alpine 可執行三家 CLI。
2. **真實工具啟動**。以固定 CLI 安裝檔、Drydock 0.7.2 wheel、Python 3.14.8 及必要的 shared libraries 建置 `linux/amd64` 工具映像。用 Harbor 的 `EnvironmentConfig.mounts` 與 `write_mounts_compose_file` 產生 Compose overlay，逐一啟動以下三個無網路容器。掛載點 `/opt/drydock-eval`，禁止寫入。各題測畢都已移除容器，保留映像。

Runtime 引用為 `drydock-eval@sha256:d55b73d972a9e6f22751866e1242c853bcee8e1fc6a280441bd346b9f1748317`。本機 tag 為 `drydock-eval:mount-poc-7883f18`，Docker 顯示 1.76 GB。未發布至 registry，該數字不代表額外磁碟寫入量。

| 官方 Task | 官方映像 digest 前 12 碼 | CLI 版本檢查 | dry-worker 偵測 |
| --- | --- | --- | --- |
| cancel-async-tasks | `84c7fae6b256` | 三家成功 | 三家 available |
| regex-log | `90101b2e8153` | 三家成功 | 三家 available |
| multi-source-data-merger | `8b32782078ff` | 三家成功 | 三家 available |

重播時先取得相同 digest 與平台，先核對容器 `.Image`、掛載來源、類型與唯讀屬性，再於容器執行以下命令。本機若仍保留該 Runtime，可搭配官方題目映像重播啟動檢查。全新 checkout 需先由 TASK-003 補齊可重建的工具映像和 自動化測試。

```sh
export PATH="/opt/drydock-eval/bin:$PATH"
claude --version
codex --version
agy --version
dry-worker --help
dry-worker backends --json
```

三題皆回報 Claude Code 2.1.355、Codex 0.174.0、agy 1.6.2。前兩者 workspace access 與 browser 為 true。agy 兩項皆為 false，`available=true` 僅證明 CLI 可被辨識。[當時支援表](../../src/drydock_agents/adapters/support.toml) 的 agy workspace access 與 web hooks 限 1.5.x，不可放寬產品檢查來完成評測。2026-12-23 合併 main（`22d7d75`）後，產品支援表已含 agy 1.6 與 Codex 0.172–0.179。此結果須以新版 Drydock wheel 重建 Runtime 後重測。

**證據邊界**。本輪未經 `Trial.create/run` 派工，未測正式計時器、arm64 Runtime、所有官方題目、三家並行登入、正式驗收或執行效率。先前同 UID 可讀假憑證的問題仍存在。E9 只有部分證據，E3–E5 不因此放行。

## Runtime 依賴實測

2026-12-23，macOS ARM64，Docker 29.10.2（containerd image store）。使用官方發佈檔，sha256 與官方公布值一致：Claude Code 2.1.357 `linux-x64`、Codex 0.179.0 npm `linux-x64` 與 `linux-arm64`、agy 1.6.3 `linux_x64`。執行檔以唯讀 bind mount 掛入，不連網、不帶憑證。PoC 的 `drydock-eval:mount-poc-7883f18` 已不在本機。

**依賴分析**。Claude Code 只依賴 glibc 核心函式庫，最低 2.17。agy 最低 2.26，另引用 `GLIBC_PRIVATE` 的 `_dl_get_tls_static_info`。Codex、其附帶的 `rg` 與 `bwrap` 皆為靜態連結。Codex 的 npm 啟動腳本只是 `execve` vendor 內的執行檔。

| 映像（amd64） | glibc | bash | ps | `agy --version` | `claude --version` | `codex --version` |
| --- | --- | --- | --- | --- | --- | --- |
| debian:bullseye-slim | 2.31 | 有 | 缺 | 1.6.3 | 2.1.357 | 0.179.0 |
| python:3.13-slim-bookworm | 2.36 | 有 | 缺 | 1.6.3 | 2.1.357 | 0.179.0 |
| ubuntu:24.04 | 2.39 | 有 | 有 | 1.6.3 | 2.1.357 | 0.179.0 |

**Codex sandbox**。以非 root 使用者執行 `codex sandbox -- sh -c ...`：

| 條件 | 結果 |
| --- | --- |
| Docker 預設 seccomp（amd64 與 arm64） | 失敗：bwrap 無法建立 user namespace |
| `seccomp=unconfined`，arm64 原生 | 成功：命令執行，寫入被唯讀政策擋下 |
| `seccomp=unconfined`，amd64 在 ARM 主機上模擬 | 失敗：Codex 安裝自己的 seccomp 過濾器時回傳 EINVAL。推測是模擬器限制，待在原生 amd64 主機確認 |

Harbor 內建的 Codex agent 以 `--dangerously-bypass-approvals-and-sandbox` 執行，不使用 sandbox。Drydock 的 Codex workspace access 依賴 Codex sandbox。另外，`CODEX_HOME` 位於 `/tmp` 時 Codex 會警告無法建立輔助程式。

**未驗證**。Claude Code 的工具執行是否需要 ps、agy `--sandbox` 在容器內的行為，都需要登入後的實際派工才能確認。

## Codex 容器邊界決策

2026-12-24 決定 Codex 以容器為安全邊界，設計見 [Codex 以容器為邊界](SYSTEM_DESIGN.md#harbor-如何啟動兩種模式)。另以 Claude Code worker（claude-opus-5-6，effort high）審查方案，以下各點均由主 agent 再查證。

**官方與社群依據**。

- 官方安全文件：「When you run Linux in a containerized environment such as Docker, the sandbox may not work if the host or container configuration blocks the namespace, setuid `bwrap`, or `seccomp` operations that Codex needs.」並建議「If the container is your intended security boundary, run Codex with `--sandbox danger-full-access` inside the container」（[Agent approvals & security](https://learn.chatgpt.com/docs/agent-approvals-security.md)）。
- [linux-sandbox README](https://github.com/openai/codex/blob/main/codex-rs/linux-sandbox/README.md)：bubblewrap 負責檔案系統與 namespace 隔離，seccomp 負責系統呼叫過濾。無法建立 user namespace 時只在啟動時警告。
- [openai/codex#16211](https://github.com/openai/codex/issues/16211) 及其重複回報：Docker 內出現 `bwrap: No permissions to create a new namespace`。
- amd64 模擬下的 `EINVAL` 沒有找到文件或回報，仍是推測。

**Drydock 程式事實**。

- Runner 以私有 workspace 為 cwd（`core/runner.py:234`）。Codex adapter 只把 `--worktree` 加入 permission profile 的可寫根目錄（`adapters/codex/workspace_access.py:162`）。原生權限不是 read-only 或 workspace-write 時拒絕授權（`:146-154`），錯誤碼為 `workspace_access_unsupported`。
- 沒有授權且非 resume 時不加任何 sandbox 參數（`:206-209`）。一般派工只加 Dry 設定、`web_search` 與 effort（`adapters/codex/adapter.py:137-153`），不過濾 profile 的 `sandbox_mode`。Drydock 只把 `CODEX_HOME` 指向 profile（`core/profiles.py:124-150`）。

**Harbor 事實**（0.29.0）。

- 內建 Codex agent 以 `--dangerously-bypass-approvals-and-sandbox --skip-git-repo-check` 執行（`agents/installed/codex.py:2296-2297`）。
- Trial 定義了 verifier、agent、artifacts 三個輸出目錄的綁定（`trial/trial.py:2109-2142`），但只在 `auto_mounting=True` 時才綁定到 Host，預設關閉（`environments/base.py:314-340`）。2026-12-24 Docker 驗收確認預設情況下 agent 容器沒有 bind mount，輸出改為事後複製。審查時曾誤判為預設綁定，已更正。
- 白名單 sidecar 與 agent 容器共用網路（`environments/docker/docker.py:542`）。nftables 放行帶 mark `114514` 的封包、本機位址、`resolv.conf` 的 DNS 與 ICMP，其他 TCP 轉給 gost 依 SNI 比對白名單，其他非 TCP 拒絕（`harbor-docker-egress-control-sidecar/bin/network-policy:62-82`）。root 程序持有 `CAP_NET_RAW` 時可能自行設定 mark，因此改用非 root 帳號並加 `no-new-privileges`。gost 放行後連往 SNI 主機名稱還是原始 IP 尚未確認。
- Task 設定支援 `[agent] user`（`models/task/config.py:345`）。

**v1 Terminal-Bench 是否需要 root**。掃描十題的 `instruction.md`、`environment/Dockerfile`、`task.toml` 與 `tests/`：產物都在 `/app`，Dockerfile 沒有 `USER`，`task.toml` 未指定使用者，測試不檢查檔案擁有者，說明不要求寫入系統路徑。cancel-async-tasks 說可自行安裝套件，但 Agent 階段本來就只放行 harness 主機，與帳號無關。

## 2026-12-21 實作驗收

以下是本機工作樹在設計提交 0ea5b1f 之後的結果。重播見 [離線操作](../../evaluation/README.md#離線操作)、[Docker 驗收](../../evaluation/README.md#無憑證-docker-驗收)。以下數據均不涉及正式模型。

2026-12-25 任務已改為 vertical slice 編號，下表為改編號前的舊版紀錄：舊 TASK-004 為 HumanEval（現 TASK-008），舊 005 為排程（現 007），舊 006、007、008 為三家（現 004、005、006）。

| 任務 | 已核對 | 尚缺的證據 |
| --- | --- | --- |
| TASK-001、002 | 將 HEAD 與未提交的 evaluation 檔案匯入獨立暫存目錄，兩個 uv sync --locked --offline 通過。產品依賴樹不含 Harbor。核對官方 10 題來源及 tests 子樹、5 題原始資料與測試。預覽 45 對，模擬完整 90 筆後新增 0。 | 程式碼提交後仍須從該 revision 重播。 |
| TASK-003 | ARM64 主機以 amd64 執行 cancel-async-tasks。兩個不同容器以同一映像 f772ad088823 啟動。Harbor 原 verifier 兩次皆回報 reward 0，符合只寫入標記的預期。 | 目前只建置首題假 Claude。未驗證所有題目映像、正式工具與全生命週期清理。 |
| TASK-004 | HumanEval/0 兩模式在映像 ccb1c33d7d78 生成無效答案，均未通過。另以獨立 verifier 測原參考答案通過、錯誤答案失敗、無限迴圈逾時與回收。 | 未使用正式模型。 |
| TASK-005 | 手動時鐘驗證補位、來源互斥及限流零重試。跨程序爭用同來源被拒。CLI 驗證單對、續跑、追加 #2、拒絕漂移及未知狀態。 | Docker 仍限單對。跨程序 CPU、記憶體、磁碟聯合預留、異常租約自動盤點及真實多容器峰值尚未完成。 |
| TASK-006 至 008 | 三家各有替身證據檢查與用量測試。兩個 Docker 映像以隨機假值驗證唯讀掛載不可寫，但相同身分的子程序可讀。 | E3 未放行。E4、E5 受阻。未接入 OAuth、更新、真實 harness 映像與模型。不得依替身結果放行。 |
| TASK-009 | 六組離線報告、總和、分母、缺值、額外嘗試和穩定重建皆經測試。四筆 Docker 紀錄皆 failed_verification，未計入效能改善。 | E8 正式覆蓋待訂閱隔離及正式執行。 |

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

此次沒有啟動 Docker、登入任何 harness、使用真實 OAuth 或執行正式題目。此為最早的離線證據，後續驗收進度見上方紀錄。

## 驗證順序

這是正式放行順序。開發可先以替身交付各條路徑，見 [任務表](LLD.md#開發順序)。E5 需同一家取得兩個題庫的真實配對證據，全部受阻時維持未驗收。

| 階段 | 如何驗證 | 可進入下一步的條件 |
| --- | --- | --- |
| 1．離線與題單（E1、E2） | 從乾淨 checkout 分別安裝兩個專案。檢查產品依賴沒有 Harbor。鎖定公開題號和版本，產生全部、單一 harness、單一題目的計畫。 | 完整清單為 15 題、45 對，單題單家為 1 對。只產生計畫時沒有模型請求。 |
| 2．無憑證容器（E3、E9） | 先用 [Cookbook simple-task](https://github.com/harbor-framework/harbor-cookbook/tree/main/harbor_cookbook/recipes/simple-task) 或等效的無模型接線測試核對安裝、cwd、產物、verifier。再放入唯一假憑證，涵蓋正常、失敗、取消、逾時和重新啟動。 | Host 來源未改寫。任務程式及驗證器讀不到假憑證，映像、一般可寫層、日誌及產物無殘留。未清除的容器可辨識並回收。 |
| 3．逐家登入（E4） | 在可信任的最小環境分開驗證 Native、Dry 的訂閱來源、更新與下一個乾淨容器能否登入。透過 Login Container 分別核對 Claude OAuth、Codex 認證檔及 agy Linux keyring。 | 只讓兩種模式都能確認訂閱且通過隔離測試的 harness 進入模型評測。其餘記錄受阻，不切換付費 API。 |
| 4．首組實測（E5） | 由正式題單挑一題 Terminal-Bench，單一支援的 harness 跑一對，再跑一題 HumanEval。核對同一計時邊界、官方驗收、用量來源及原始記錄。 | 能解釋各組結果、失敗與缺值。同一批次及設定可沿用。 |
| 5．報告及恢復（E6、E7、E10） | 用固定測試資料測試正負節省、零分母、快取、缺值、單邊失敗與逾時。模擬中斷、設定變更和明確重跑。 | 不呼叫模型就能重建報告，未明及已完成項目不自動重跑。可在前幾階段先以替身開發此部分。 |
| 6．其餘題目（E8） | 逐題執行其餘可用配對。依 harness 及題庫分列成果與受阻原因。 | 六個 harness × 題庫組合都有結果或可追溯的限制。報告如實標明覆蓋率。 |

## 映像與排程驗收案例

以下是待實作的驗收案例。先使用模擬時鐘、假認證來源和可控制完成順序的執行器。再用無密鑰 Docker 測試核對實際容器數、映像與回收行為。

| 案例 | 預期結果 |
| --- | --- |
| E9 映像共用 | 同題同家兩個容器的 Task、Runtime digest 分別相同，容器 ID 相異。確認掛載唯讀、原題設定未變、不同題可重用 Runtime，未產生每題 Hybrid Image。 |
| E9 不相容 | 模擬 classic store、平台不符、目標路徑衝突、缺 loader、能力不符、Runtime 或 Task digest 漂移。停止受影響配對，不變更主機設定。 |
| E9 完整接線 | 兩模式都經 Harbor Trial 交付產物，保留原題判分。HumanEval 轉換後測原參考解、無效答案與逾時。獨立 verifier 只取得宣告的 completion。 |
| E10 容量 | 測多個 OS 程序與殘留容器：不同家可同時執行兩個，同一家、第三個與獨占檢查都被拒絕。 |
| E7、E10 中斷 | 在準備、派送邊界、執行和驗收時送 Ctrl+C。未啟動者可續跑，已執行者須走完驗收與清理。另測重複 callback、斷電、鎖競爭、磁碟滿及未回收租約。 |
| E7、E10 限流與恢復 | 限流不自動重送，其他來源可執行。未明且清理已確認可手動追加 #2，#1 仍為未明。改變試次設定時拒絕續跑。 |
| E6、E8 規模與統計 | 以大量合成題單驗證分頁派工與增量狀態更新。刪除匯出的報告後只靠結果紀錄重建。 |

## E1–E10 證據

2026-12-29 的狀態。之前各節是當時的紀錄，以本表為準。

| 編號 | 狀態 | 證據 | 尚缺 |
| --- | --- | --- | --- |
| E1 | 通過 | 將目前檔案匯入獨立目錄，兩個專案分別 `uv sync --locked --offline` 成功，離線測試通過。產品環境沒有 Harbor。 | CI 的 evaluation job 需 push 後確認 |
| E2 | 通過 | `plan` 列出 15 題、45 對、90 次，可縮小到單一配對，不送出請求。 | 無 |
| E3 | 通過 | 兩個平台的 Runtime 邊界檢查各六項通過，見 [TASK-007](TASK-007-schedule.md)、[TASK-012](TASK-012-parallel-harnesses.md)。 | 無 |
| E4 | 通過 | 三家的登入、更新寫回，以及 Dry 使用更新後的登入都已實測，見 [TASK-004](TASK-004-claude.md)、[TASK-005](TASK-005-codex.md)、[TASK-006](TASK-006-agy.md)。 | 撤銷登入由使用者在評測結束後操作 |
| E5 | 通過 | 三家都完成兩個題庫的真實配對，時間與用量皆有紀錄。 | 無 |
| E6 | 通過 | 離線測試涵蓋所列情況，真實批次的報告重算後逐位元相同，見 [TASK-009](TASK-009-report.md)。 | 無 |
| E7 | 通過（離線） | 續跑、重跑另存與設定變更拒絕皆有離線測試。 | 真實批次沒有中斷過 |
| E8 | 通過 | 六組各題完成，共 45 對、90 次，沒有受阻或未執行的項目，見 [TASK-009](TASK-009-report.md)。 | 無 |
| E9 | 通過 | 派工時核對 Task 與 Runtime digest、平台與唯讀掛載，真實配對的容器 ID 皆不同。 | 無 |
| E10 | 通過 | Codex 與 Claude Code 的真實批次同時執行，重疊紀錄與實際時間一致；同一家與第三個被拒絕，見 [TASK-012](TASK-012-parallel-harnesses.md)。 | 無 |

## 實作前要處理的差距

- 版本支援以 Drydock 的 [支援表](../../src/drydock_agents/adapters/support.toml) 為準，evaluation 不另存白名單。預檢讀取容器內 `dry-worker backends --json` 的 `feature_support`，規則見 [訂閱放行條件](LLD.md#訂閱放行條件)。「CLI 已安裝」不等於權限能力已支援。agy 的 [Web hook 預檢](../../src/drydock_agents/adapters/agy/adapter.py) 由 Drydock 在派工時檢查。
- 現有 PoC 只傳遞 model、backend、worktree，尚未核對兩組實際 effort、權限與模型映射。它記錄的 worker_elapsed_s 僅供診斷，不能直接拿來與另一組的 Harbor 總時間比較。
- 隔離標準已定為：Agent 階段讀得到憑證是已接受的限制，以 Agent 階段的 `allowed_hosts` 防止外洩，驗收前移除憑證，見 [訂閱放行條件](LLD.md#訂閱放行條件)。容器邊界已定為非 root 帳號加 `no-new-privileges`，Codex 兩模式以 full access 執行，見 [Codex 容器邊界決策](#codex-容器邊界決策)。各家必要主機、allowlist 下兩模式能否正常運作、mark 與偽造 SNI 能否繞過白名單、Codex 在 amd64 模擬下能否執行命令，以及撤銷單次評測登入的方式仍待實測。v1 的 Terminal-Bench 驗收腳本會從 apt、astral.sh 與 PyPI 下載工具，所以驗收階段維持原題網路。
- 各家模型與推理強度、每題資源預算及認證更新方式仍待確認。[LLD](LLD.md) 定義預定介面與驗收責任。操作前須確認對應任務已交付。
