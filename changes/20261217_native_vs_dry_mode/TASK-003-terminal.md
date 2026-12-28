---
id: TASK-003
title: 以 Harbor 驗證單題雙模式與容器回收
status: done
depends_on: [TASK-002]
---

# TASK-003 以 Harbor 驗證單題雙模式與容器回收

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E3、E9](README.md#驗收條件)

## 起點與交付

[TASK-002](TASK-002-plan.md)。使用 TASK-002 的一題 Terminal-Bench 與 TASK-001 的兩種 Agent。交付 images.py、terminal.py、capacity.py 的單筆獨占租約及 smoke --docker 路徑。此階段跨程序獨占執行，保留最多兩個容器的硬限制。

## 實作範圍

- 依 [題單和計畫](LLD.md#題單和計畫) 精簡 v1.json：移除已在 `task.toml` 的資源、映像、網路與時限欄位，改由 `task.toml` 讀取。題目以 `harbor download` 取得，以 `harbor lint` 與 digest 核對。
- 依 [容器契約](LLD.md#容器與執行契約) 準備選中的原題，移除固定首題限制。依 [Runtime 內容](SYSTEM_DESIGN.md#共用-runtime-image-mount) 交付可重建的三家共用 Runtime Image（版本清單、Dockerfile 與 `images.py`）、工具校驗、計時器及唯讀掛載預檢。依 [PoC 紀錄](VALIDATION.md#runtime-掛載驗證) 重播三個環境，分開記錄 CLI 啟動與實際功能。核對差異、實際映像、工作目錄、使用者、服務及限制。只用無憑證建置內容與替身。加入容器內共同計時器。
- 每次嘗試單一 Harbor Trial、獨立容器及暫存區。固定替身提交可辨識產物，跑原 verifier 並讀 reward，允許原題判失敗。另用無模型接線案例證明正向驗收。
- 依 [每輪的安全檢查](SYSTEM_DESIGN.md#每輪的安全檢查) 建立容器邊界：同一個非 root agent 帳號（Harbor `[agent] user`）、`no-new-privileges`、Docker 預設 seccomp 且不加 capability，題目目錄在 Agent 階段前改為該帳號擁有。每輪只以 `docker inspect` 核對這些設定，不跑探測。Agent 結束後結束該帳號所有程序並刪除 `/home/agent`，才開始驗收。
- 依 [容器內的 profile](SYSTEM_DESIGN.md#容器內的-profile)，在 install 階段建立 `agent` 帳號，將 `/home/agent` 掛成可執行的 `0700` tmpfs，依模式寫入設定範本與替身登入資料，驗收前刪除整個家目錄。以替身確認 Drydock 能在該帳號下選到 profile，且 tmpfs 未帶 `noexec`。
- `agent.py` 不再寫死 `--worktree`：由各家 backend 定義宣告 Dry 是否帶 `--worktree` 與 Native 輸出格式。Native 與 Dry 傳入同一句路徑說明。
- 每輪結束後掃描 Harbor 複製到 Host 的 trial 目錄，以標籤追蹤容器與 sidecar 並在異常後由 `--recover` 移除。容器身分以 Harbor 標籤查得的容器 ID 記錄，不另做 nonce 核對；不每輪 export 容器或 save 映像。
- 依 [訂閱放行條件](LLD.md#訂閱放行條件) 交付一次性邊界檢查命令（`smoke --docker --boundary`），以假憑證在一個 Trial 中驗證 sudo 與 setuid 無法升權、無法設定封包 mark、偽造 SNI 與未列主機連不到、隔離反例會被抓到（寫入可寫層與 trial 目錄各一次），並掃描映像、可寫層與日誌。結果連同 Runtime digest、Harbor 版本與安全設定指紋寫入紀錄；`execute` 執行 live 前要求有相符紀錄。任一項不成立時只跑完全無憑證的接線案例，記錄受阻。

## 驗收

- 離線測快取失效、錯誤 digest、原題差異、超過兩容器或未知峰值。另以 Docker 實跑所選題的 sandbox 配對，提供兩個不同容器 ID、相同 Task 與 Runtime digest、image 掛載 RW=false、原題判分與跨輪無殘留證據。
- 正常、錯誤、逾時、取消、重啟後檢查來源未改、Harbor 輸出及產物無假值。刻意讓隔離檢查失敗時驗證禁止 live。
- 以 Docker 跑一次邊界檢查，證明 agent 帳號非 root、無法以 sudo 或 setuid 升權、無法設定封包 mark，驗收前 agent 程序已結束、家目錄已刪除，並產生紀錄。缺紀錄或紀錄不符時 live 被拒。
- 交付可重用的 PreparedTask、RuntimeSpec、租約、隔離檢查與 Harbor 執行器介面。驗證不相容平台、路徑衝突及缺少 containerd 時安全停止。離線成功不能替代 Docker 證據。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked python -m unittest checks.check_terminal
```

## Review 後驗證紀錄

### 簡化前的版本

- Reviewer 在套用第 1–11 項修正的 scratch 副本完成 Docker 驗收。接線兩模式 reward 均為 1。Claude / cancel-async-tasks、Codex / regex-log、agy / multi-source-data-merger 三對均使用不同容器、相同 Task 和 Runtime digest，掛載 RW=false。白名單、偽造 SNI、清理、殘留、error / timeout / isolation 反例、跨程序獨占、強制終止後恢復、arm64 建置及架構不符拒絕均通過。
- 更正容器契約的實測前提。Harbor 0.29.0 預設 auto_mounting=False，三個輸出目錄由 Harbor 複製，禁止 agent 容器帶 bind mount。以 image mount 的 Name 和 root 唯讀 nonce 核對身分。官方 lint 僅略過 shared-verifier。隔離反例寫入普通可寫層，由 export 掃描攔截。
- 工作樹已納入第 1–18 項修正。使用暫存目錄作 UV_CACHE_DIR，執行完整離線 unittest discover，55 項通過。檢查涵蓋鎖檔建置輸入、Rosetta、Nonce、TLS、替身命令、錯誤訊息、setuid 檔案清除及預檢釋放租約。
- 2026-12-24 Reviewer 以當時工作樹（非 scratch 副本）重跑 Docker 驗收：`build.sh amd64`、`build.sh arm64` 直接成功，三家 CLI 版本正確。接線兩模式 reward 均為 1。三對原題各用兩個不同容器、相同 Task 與 Runtime digest、RW=false，白名單探測與清理殘留檢查各兩次通過，替身 reward 0 屬預期。error、timeout、isolation 反例均以 exit 3 結束並顯示原因，isolation 回報 `blocked:credential_isolation`。第二筆被獨占租約擋下。強制終止後 `--recover` 清除容器、sidecar 與租約。arm64 Runtime 搭 amd64 題目回報 `runtime_incompatible` 且不留租約。pre-commit（含 ruff format 與 ty）通過。
- 未測：Ctrl-C 中斷（回收路徑由強制終止涵蓋）、非 containerd 的 Docker 設定（由離線檢查涵蓋）。未使用真實登入或模型，live 維持受阻。

### Review 後簡化

每輪改用 Harbor 設定與 Docker inspect 核對執行條件，以標籤記錄容器 ID。兩種模式都在 Harbor 恢復原題網路前清理背景程序和家目錄，容器回收後掃描 Host trial 輸出。升權、封包 mark、網路探測、兩種刻意外洩、故障清理及 Docker 殘留掃描移至 `smoke --docker --boundary`。live 必須有符合 Runtime、平台、Harbor、Docker 版本與安全設定的通過紀錄。

簡化後離線 unittest discover 共 59 項通過，pre-commit 通過。

2026-12-24 Reviewer 以簡化後的工作樹重跑 Docker（amd64 Runtime 重建，題目 `polyglot-c-py`，替身 claude）：

- 一次性邊界檢查 `smoke --docker --boundary` 通過，耗時約 7 分鐘：正常、外洩到可寫層、外洩到 trial 目錄、error、timeout、cancel 六項皆通過，紀錄寫入 `.smoke-leases/boundary/`，含 Runtime digest、平台、Harbor 0.29.0、Docker 29.10.2 與安全設定指紋。
- 接線配對兩模式 reward 1，耗時約 30 秒。一般配對兩個不同容器、相同 Task digest、RW=false，替身 reward 0 屬預期，耗時約 2 分鐘，每輪不再執行容器內探測。結束後無容器與租約殘留。
- 第二筆被獨占租約擋下；強制終止後 `--recover` 清除容器與租約，無殘留程序。
- pre-commit 的 ruff format 改動 `measure.py` 後，舊 Runtime 內的副本雜湊不符，預檢正確拒絕執行；但錯誤只印出整段 `docker run` 命令，看不出是哪個檔案漂移，待改善。重建 Runtime 後上述配對、獨占、恢復與邊界檢查（約 6 分鐘，六項通過）全部重跑通過，以重建後的結果為準。
- 題目映像須先依 README 以 `docker pull` 取得，預檢不會自動下載。
- 未重跑：arm64 Runtime、codex 與 agy 替身。尚未使用真實登入或模型，live 維持受阻。

### polyglot-c-py 重播後調整

取消下載 agent 日誌，verifier 只取 reward.txt、reward.json 和 ctrf.json，保留整個 Host trial 目錄的一次掃描。Host 反例改在該目錄直接放入假值。移除執行時 sandbox 副本雜湊比對與重複寫入測試，保留 CLI 版本、Runtime digest 及 RW=false 核對。缺少題目映像時提示完整 pull 命令。離線測試 62 項通過，pre-commit 通過。

2026-12-24 Reviewer 重建 amd64 Runtime 後以 `polyglot-c-py` 重播：

- 接線配對兩模式 reward 1（約 40 秒），替身配對兩個不同容器、相同 Task digest、RW=false（約 2 分鐘）。
- 執行期間記錄 trial 目錄出現的檔案只有 `config.json`、`lock.json`、`trial.log`、`artifacts/manifest.json`、`verifier/reward.txt`，`/logs/agent` 未帶回。`result.json` 在結束前寫入、掃描後即刪除，輪詢未捕捉到。
- 缺少題目映像（distribution-search）時回報映像名稱與 `docker pull --platform linux/amd64 …` 命令。
- 邊界檢查六項通過（約 6 分鐘），紀錄寫入。
- ruff format 改動 sandbox 檔案後，未重建的 Runtime 仍可正常執行接線配對，不再因排版被擋。
- 未重跑：arm64 Runtime、codex 與 agy 替身。尚未使用真實登入或模型，live 維持受阻。

### 失敗 trial 留存

掃描通過的失敗 trial 移至私有 retained-trials 目錄並輸出路徑。成功、掃描失敗及邊界檢查的預期故障不留存。離線測試涵蓋權限、取消與恢復時忽略留存目錄，63 項通過，pre-commit 通過。

2026-12-25 Reviewer 以 `polyglot-c-py` 重播：接線配對（reward 1）未留存；error 反例留存 `retained-trials/<trial>/`，權限 `0700`，含 `exception.txt`、`trial.log`、`result.json`、`verifier/ctrf.json`、`verifier/reward.txt`，路徑印在輸出中；`--recover` 清除租約但不動留存目錄；替身配對兩模式 reward 0 皆留存。

### 結案

2026-12-28：arm64 Runtime 以 HumanEval 題目完成接線、替身配對與邊界檢查（見 [TASK-008](TASK-008-humaneval.md)）。真實登入的配對見 TASK-004 至 006。上方「未重跑」的項目已由這些紀錄補齊。
