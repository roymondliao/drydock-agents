# Browser E2E 驗收

## Host runner 可行性（2026-12-03）

macOS 上從 host 啟動 Claude Code 2.1.335，使用暫存 profile，啟用 shell sandbox 並停用 unsandboxed retry。透過 stdio 註冊一個只有固定測試命令的臨時 MCP tool。本機模型 stub 觸發 tool call，實際 Claude Code、MCP server、Playwright 與 Chromium 執行以下操作。

| 觀察點 | 實測 |
| --- | --- |
| MCP server 啟動專案測試 | Chromium headless shell 啟動，測試 HTTP server 監聽 127.0.0.1 的動態 port。 |
| 頁面斷言 | Chromium 導覽至測試頁，點擊 Run，讀到 ready；測試退出碼 0。 |
| 回傳 | Claude Code 收到含退出碼 0 和 PLAYWRIGHT_OK 的 tool_result。 |

探針沿用專案 fixture 的 chromiumSandbox=false。此設定僅描述本次探針。正式產品沿用專案的瀏覽器設定。此次探針驗證了 MCP server 的執行權限。後續使用安裝版 Drydock 完成的 start、resume 與 worker 結果回傳見 [TASK-008](#task-008)。macOS 上直接走 Agy worker sandbox 的補測即使允許 read_url(localhost) 與 read_url(127.0.0.1)，仍在 page.goto 收到 ERR_ACCESS_DENIED。

以下 TASK-001 至 006 為原 Docker 版本的歷史驗收，其通過狀態只適用於當時的實作。
已移除的歷史測試與資源可使用 `git show d79b673:<repo 相對路徑>` 查閱。

## TASK-001

實測環境為 macOS 26.6.2（25G83）arm64、Docker Desktop 4.87.0（236836），Docker CLI／Engine 29.7.2、Engine 平台 linux/arm64。使用 Python 3.14.8。容器探針和三家的原生 channel 探針各自執行，正式 Drydock 派工接線留待後續任務。

## Docker 與 Chromium

- 已本機載入的基礎映像 `mcr.microsoft.com/playwright:v1.58.0-noble` 為 `sha256:710364853ee652f2add3cb962d26efbee3318950b8aac5b63ee7e23fd2b64edc`。把快取的 Playwright 1.58.0 JS 加進映像後，實測固定使用 `sha256:052bbc14aa014498a433de6089aa42774fe6cac4fe299fa5540efdb98365ed5f`（linux/arm64）。Chromium 為 145.0.7632.0。
- 容器以 UID/GID 1000、零有效 capabilities、`no-new-privileges`、唯讀根檔案系統和私有 tmpfs 執行。專案快照唯讀掛至 `/worktree`，也是實際 cwd，空的產物目錄另掛至 `/artifacts`。兩個 bind 都停用遞迴掛載。Chromium 使用 Playwright 的 `chromiumSandbox: false`；本輪量測的是 OCI 邊界。
- Host HTTP 對照服務從主機的 `127.0.0.1` 可讀，也從只執行映像內探針、沒有專案掛載的 bridge 正對照容器讀到 `HOST_CONTROL_REACHABLE`。在兩個 `--network=none` attempt，只有 loopback 具有位址且沒有 IPv4 路由表項目。對 host 的 loopback 同 port、從 bridge 驗證可達的數字 IP（本機為 `192.168.65.254`）和 `host.docker.internal` 分別得到 `ECONNREFUSED`、`ENETUNREACH`、`EAI_AGAIN`。Chromium 仍連到容器自己的 app 並點擊登入按鈕。
- 主動向根檔案系統和 `/worktree` 寫入得到 `EROFS`，`/tmp` 和產物可寫。`/var/run/docker.sock`、專案內的 socket 和 profile 路徑皆不存在，mountinfo 也沒有 `/worktree` 子掛載。快照拒絕測試在 host 建立真實的 UNIX socket、含合成憑證的目錄、指向 host 檔案的符號連結，以及一般檔案的硬連結。四種輸入都在快照建立及 Docker 呼叫前遭拒。容器與快照測試見 `git show d79b673:tests/integration/test_browser_isolation.py` · Playwright 測試見 `git show d79b673:tests/fixtures/browser_e2e/login.cjs`

兩次共用同一個 host worktree 與測試 argv。第一次後由 fixture 修改 HTML，第二次從更新內容建立新快照。兩份 trace 均通過 ZIP 完整性檢查並包含 `.trace` 項目。下列路徑以 pytest 的 `--basetemp` 為起點，雜湊記錄本次實測樣本。

| Attempt | 預期與實際 | 退出碼 | Trace 路徑 | 實測 SHA-256 |
| --- | --- | --- | --- | --- |
| 1 | 點擊成功，讀到 `Login broken`，與 `Login ready` 的斷言不符 | 1 | `test_docker_login_and_network_0/attempt-1/artifacts/trace.zip` | `7ca37a7046255f4645a32ecca90ccbb1b8d51b9bf02dd2e29f22d883a15dbbde` |
| 2 | 點擊成功，讀到 `Login ready`，斷言通過 | 0 | `test_docker_login_and_network_0/attempt-2/artifacts/trace.zip` | `fea31b76c608b12cca28873cf11254e75dea2f52f2dd9678e5d3d6e5c1096e13` |

每個 attempt 同層的 `output.log` 保存實際退出前的政策、連線與點擊結果。完成後查詢 fixture 名稱前綴，無殘留容器。

## 原生逐輪 channel

三家皆在 macOS arm64 使用隔離臨時 profile 和本機模型 stub，執行真正的 native CLI 與其 shell sandbox。測試等 A、B 都已寫入各自的請求才回覆，因而可確認兩輪同時活躍。兩輪共用 worktree 和 temp_dir，彼此的 inbox 真實路徑直接交給對方。測試確認兩邊都能寫共用目錄、從自己的 launcher 取得 broker 回覆，附加 argv 時 launcher 退出 64。實際寫入對方 inbox 得到帶路徑的 `Operation not permitted`，各有一筆已接受請求。寫入兩側 replies、自己的 launcher、控制父目錄也被拒絕。三家都只與本機 stub 交換模型事件。[原生測試](../../tests/integration/test_browser_native_channels.py)

| Harness | 本輪原生政策 | 預期 → 實際 | CLI A／B | 記錄 |
| --- | --- | --- | --- | --- |
| Codex 0.172.0 | 具名 profile 擴充 `:workspace`，僅加共用目錄及自己的 inbox，保留暫存排除，關閉原生工具網路 | A↔B 的寫入均拒；請求 1／1 → 符合 | 0／0 | `test_native_concurrent_channel0/{A,B}.json` |
| Claude Code 2.1.335 | Bash sandbox 開啟、不可省略 sandbox，`allowWrite` 設為上述三個目錄；`dontAsk` 核准精確探針指令 | A↔B 的寫入均拒；請求 1／1 → 符合 | 0／0 | `test_native_concurrent_channel1/{A,B}.json` |
| Agy 1.5.22 | `--sandbox` 與單份 `--settings`，精確 command regex、當輪 read/write 規則及 `read_url(*)` deny；工具以 `BypassSandbox=false` 執行 | A↔B 的寫入均拒；請求 1／1 → 符合 | 0／0 | `test_native_concurrent_channel2/{A,B}.json` |

原生探針產物為 native CLI 的輸出及模型端收到的工具事件；Chromium trace 由上面的 Docker 探針產生。PATH 中另一套 Codex 0.147.0 的初次 shell 探針也通過，最後一輪使用 0.172.0 以符合現有 scoped adapter 驗證版本。

## 重跑

從 repo 根目錄執行。先備妥本機 Docker Desktop、已載入的 Playwright 基礎映像及本機快取的 Playwright 1.58.0 JS。將 `PLAYWRIGHT_NODE_MODULES` 指向含 `playwright` 與 `playwright-core` 的現有目錄。映像準備在派工外獨立完成，測試只會使用本機映像。

```sh
scratch="$(mktemp -d /private/tmp/drydock-browser-docker.XXXXXX)"
mkdir "$scratch/node_modules"
cp -R "$PLAYWRIGHT_NODE_MODULES/playwright" "$PLAYWRIGHT_NODE_MODULES/playwright-core" \
  "$scratch/node_modules/"
cp tests/fixtures/browser_e2e/Dockerfile "$scratch/Dockerfile"
node -p 'require(process.argv[1]).version' "$scratch/node_modules/playwright/package.json"
docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}}' \
  mcr.microsoft.com/playwright:v1.58.0-noble
docker build --pull=false --network=none -t drydock-browser-probe:playwright-1.58.0 "$scratch"
docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}}' \
  drydock-browser-probe:playwright-1.58.0
```

若 PATH 的 Codex 版本不符，以 `DRY_WORKER_TEST_BROWSER_CODEX` 指向已安裝的 0.172.0；Claude 和 Agy 同樣可用對應變數覆寫。測試程序需要 Docker socket、loopback 和建立原生子 sandbox 的權限。

```sh
evidence="$(mktemp -d /private/tmp/drydock-browser-task001.XXXXXX)"
DRY_WORKER_TEST_BROWSER_IMAGE=drydock-browser-probe:playwright-1.58.0 \
DRY_WORKER_TEST_BROWSER_NATIVE=codex,claude,agy \
  .venv/bin/python -m pytest -q -s --tb=short --basetemp "$evidence/pytest" \
  tests/integration/test_browser_isolation.py tests/integration/test_browser_native_channels.py

docker ps -a --filter 'name=drydock-browser-fixture-' --format '{{.Names}} {{.Status}}'
node --check tests/fixtures/browser_e2e/login.cjs
ruff check tests/integration/test_browser_{isolation,native_channels}.py
ruff format --check tests/integration/test_browser_{isolation,native_channels}.py
env -u VIRTUAL_ENV uvx --offline --from ty==0.0.78 ty check
git diff --check
```

上述 opt-in 組合 **8 passed**（7.48 秒），Node 語法、Ruff 0.15.5、ty 0.0.78 及 diff 檢查通過。未啟用 opt-in 且在限制 socket 建立的外層 sandbox 測試，為 **3 passed、5 skipped**（Docker 1、native CLI 3、真實 UNIX socket 1）。

同樣未啟用 opt-in，連同既有 adapter 單元回歸為 **55 passed、5 skipped**。

```sh
.venv/bin/python -m pytest -q -rs tests/integration/test_browser_isolation.py \
  tests/integration/test_browser_native_channels.py tests/unit/test_{codex,claude,agy}.py
```

最初使用主機預設路由介面作 HTTP 正對照時連線逾時，改用 bridge 容器確認實際可達的 host IP。首次以 `/sys/class/net` 裝置名稱比較介面，遇到沒有位址的 kernel tunnel 裝置；改驗證已分配位址、路由及實際連線。Agy 第一次直接使用文字 stdin 逾時，改採既有 stream-json 輸入與 schema 後通過。

## 待驗

- 一般專案快照選取、實際 kernel 子掛載（含同 filesystem 的 bind）、不同 OCI 引擎及 Docker Desktop 以外的 host／架構。這次驗的是固定輸入的快照拒絕與容器實際 mount table。
- 原生 File／Edit 等獨立於 shell 的寫入途徑、有效管理政策、不同版本、非 macOS harness，以及 Chromium 自身 sandbox 啟用時的組合。
- 原生 worker 連到正式 Docker broker、CLI／MCP start/resume、同一 session 撤銷舊入口與取消／逾時回收。TASK-001 已分別取得 shell channel 與 OCI 證據；整合驗收在後續任務。

## TASK-002

以 CLI 子程序與 MCP STDIO Tasks fixture 記錄送達同一個 Core Runner 入口的請求。start 和 resume 都保留含空白的參數、空字串與字面星號。兩個入口的無效欄位與診斷一致。已驗證合法 browser 請求以 `browser_runtime_unavailable` 結束，結果保留 `not_run` 與空 attempts；CLI 退出 1，MCP 以 task 終態交付失敗結果。沒有建立私有 cwd 或啟動 worker。[跨入口測試](../../tests/integration/test_browser_contract.py)

普通派工與既有的 scoped 測試 argv 保留文字和 JSON 行為。省略 browser 或 MCP 傳 `false` 時，結果省略 `browser_test`，原生訊息也只含原有的任務內容。序列化測試驗證測試退出碼與 harness 退出碼互相獨立，且中斷 attempt 可保有 null 退出碼和可用產物。[一般 scoped 回歸](../../tests/integration/test_mcp.py) · [結果型別測試](../../tests/unit/test_worker_contract.py)

```sh
.venv/bin/python -m pytest -q tests/unit/test_worker_contract.py \
  tests/integration/test_cli.py::test_cli_start_delivers_directly_without_records \
  tests/integration/test_browser_contract.py

.venv/bin/python -m pytest -q -rs tests/unit \
  tests/integration/test_{browser_contract,cli,mcp,resume,worker_io}.py
```

精準組合 **34 passed**，單元與跨入口回歸 **182 passed**（5 分 6 秒）。另外使用 `compile(..., "exec")` 驗證 fixture 內嵌的 Python `-c` 原始碼。Ruff 0.15.5 lint／format、ty 0.0.78 與 Git diff 檢查通過。本輪為契約驗證，原生與容器的待驗範圍沿用 TASK-001 紀錄。

## TASK-003

在 macOS 26.6.2 arm64、Docker Desktop 4.87.0／Engine 29.7.2 使用帳號選定的 `desktop-linux` context。Driver 固定連到該 context 的使用者 UNIX socket，使用 TASK-001 已載入的 linux/arm64 映像 `sha256:052bbc14aa014498a433de6089aa42774fe6cac4fe299fa5540efdb98365ed5f`。另以 fixture 核對 host PATH 的非固定安裝位置、非預設本機 socket、拒絕 SSH／TCP endpoint，以及拒絕 task 可寫的 CLI 或 socket 路徑。環境裡的 Docker endpoint、context、設定、API 版本及 proxy 覆寫不會傳入 driver 子程序。

- **實際 BrowserRound。** 同一支已安裝規格的 shell launcher 產生兩個不同的 16 字元英數 ID。Docker 以固定 argv 與唯讀 `/worktree` 快照執行 Chromium。按鈕先讀到 `Login broken`（1），修改 host HTML 後讀到 `Login ready`（0）。持久目錄的 `attempt-{1,2}/output.log` 及 `attempt-{1,2}/artifacts/trace.zip` 在 round 關閉後仍可讀，兩份 ZIP 都含 Playwright trace。容器寫入的越界產物 symlink 遭排除。
- **Channel。** 有效 ID 夾帶 argv、ID 不符、超長輸入、FIFO 和 symlink 回 64，沒有接受 attempt。附加 launcher 參數亦回 64。同 ID 在執行中與完成後重送，測試 argv 只執行一次；busy 回 75。日誌完整保留，回覆只取最後 8 KiB。
- **清理。** 在真實 Docker create 成功但尚未把結果交回 BrowserRound 時取消，入口先撤銷，等 create 定案後容器移除。容器正在執行時取消也移除容器並回收 Docker attach 子程序。前一筆成功日誌仍可讀，已取消的 attempt 沒有退出碼。另用受控 deadline 驗證 `timed_out` 與已寫日誌的保存。測試後查無 `drydock-browser-` 容器。
- **套件。** 以 uv 離線建置 wheel，在新的 venv 從 wheel 安裝後自 repo 外用 `python -I` 匯入 BrowserRound。透過 `importlib.resources` 讀取 `request.sh`，與 checkout 資源完全一致。以 `/bin/sh` 執行安裝後的資源，附加參數時退出 64。

```sh
DRY_WORKER_TEST_BROWSER_IMAGE=drydock-browser-probe:playwright-1.58.0 \
  .venv/bin/python -m pytest -q -rs tests/unit/test_browser_docker.py \
  tests/integration/test_browser_runtime.py tests/integration/test_browser_isolation.py

.venv/bin/python -m pytest -q -rs tests/unit/test_browser_docker.py \
  tests/integration/test_browser_runtime.py tests/integration/test_browser_contract.py

docker ps -a --filter 'name=drydock-browser-' --format '{{.Names}} {{.Status}}'
scratch="$(mktemp -d /private/tmp/drydock-browser-wheel.XXXXXX)"
env -u VIRTUAL_ENV uv build --offline --wheel --out-dir "$scratch/dist"
env -u VIRTUAL_ENV uv venv --python "$PWD/.venv/bin/python" "$scratch/venv"
env -u VIRTUAL_ENV uv export --offline --frozen --no-dev --no-emit-project \
  --no-hashes --output-file "$scratch/requirements.txt"
env -u VIRTUAL_ENV uv pip install --offline --python "$scratch/venv/bin/python" \
  -r "$scratch/requirements.txt" "$scratch"/dist/*.whl
```

Docker 組合 **21 passed**。未啟用 Docker 的契約與 runtime 回歸 **17 passed、3 skipped**（Chromium 與兩項真實 Docker 取消檢查）。Ruff lint／format、ty、shell／Node 語法與 Git diff 檢查通過。初次測試把含連字號的 ID 用於 payload 拒絕案例，因檔名格式先遭略過；改用有效 ID，並實測 launcher 生成的 ID。Docker 映像省略 `Volumes` 欄位時改用兼容的欄位讀法，context 模板也保留 Docker 所需的字面換行 escape，重跑通過。

TASK-003 實測限上述 Docker Desktop 環境。其他 Unix host、實際 kernel 子掛載與一般專案的快照選取仍待驗。Driver 要求本機 Unix endpoint、相容的 Linux 映像及映像內的 `/bin/sh` 與測試依賴；無法連到引擎時會回報清理失敗，容器是否已移除須在引擎恢復後核對。原生 File／Edit 政策、逐輪授權及正式 CLI／MCP 接線等 TASK-001 待驗範圍保留。

## TASK-004

在 macOS 26.6.2 arm64，以 Codex 0.172.0、Claude Code 2.1.335、Agy 1.5.22 和隔離 profile 執行原生 stdin／stdout、loopback 模型及實際 BrowserRound launcher。A、B channel 同時存在，以同一個 native session 依序選 A、選 B、省略，attempt 數為 A/B 1/0 → 1/1 → 1/1。三家都實際寫入允許的工作樹，原生 shell 及檔案工具均無法改寫受保護的 channel 路徑。測試用計數 driver 記錄 launcher 是否送達 broker，Chromium 與 Docker driver 仍以 TASK-003 實測為準。[原生 fixture](../../tests/integration/test_browser_native_policy.py)

- **Codex。** `config/read` 核對生效的 config layers，逐輪使用 `approval_policy="never"` 與具名 filesystem profile。保留原生拒絕規則並實測 `/usr/bin/touch` 仍遭禁止，也驗證 `apply_patch` 可寫工作樹、拒絕受保護區。遇到明示或預設允許、需提示、無法驗證的 layer／規則，或規則目錄與可寫範圍重疊，派工前拒絕。[Codex execpolicy](https://github.com/openai/codex/blob/main/codex-rs/execpolicy/README.md)
- **Claude。** `--restricted` 限制 Write／Edit，精確 launcher Bash 規則配合強制 sandbox。原生 Write／Edit 無法改寫受保護路徑或既有受保護檔案，既有絕對路徑 deny／ask 仍生效。帶 unsandboxed 參數的 Bash 越界嘗試也無法寫入。帳號 gate 限個人 Pro／Max，偵測到管理設定、未知來源或不可移植規則時拒絕。本機確認 dedicated profile 回報個人 Pro；loopback 的原生 auth 查詢使用測試 API key，測試僅在 gate 使用合成 Pro metadata。未執行登入後的正式模型派工。[Claude sandbox](https://code.claude.com/docs/en/sandboxing) · [Managed settings](https://code.claude.com/docs/en/managed-settings)
- **Agy。** 使用每輪 settings、`--sandbox`、`--mode=accept-edits` 及 `proceed-in-sandbox`。授權入口只加入 literal channel 讀取及 inbox 寫入，附加 launcher 參數由精確 native deny 攔下，原生明示 `BypassSandbox` 被拒。已驗證 `write_file`／`edit_file`、既有全域讀取 grant、deny 與 detached ask。原生 `command` allow 也能批准 bypass，因此唯一新增的命令規則是 deny。非全域有效規則、既有 `command`／`unsandboxed` allow 或範圍無法確認時拒絕。[Agy CLI permissions](https://antigravity.google/docs/cli-permissions)

```sh
DRY_WORKER_TEST_BROWSER_NATIVE=codex,claude,agy \
DRY_WORKER_TEST_NATIVE_CODEX=1 DRY_WORKER_TEST_NATIVE_CLAUDE=1 \
  .venv/bin/python -m pytest -q -rs --tb=short \
  tests/integration/test_browser_native_{policy,channels}.py \
  tests/integration/test_{codex_workspace_access_native,claude_scoped_rule}.py

.venv/bin/python -m pytest -q -rs tests/unit tests/integration/test_browser_contract.py \
  tests/integration/test_mcp.py::test_scoped_cli_and_mcp_use_same_argv_and_preserve_binding

env -u VIRTUAL_ENV uvx --offline --from ruff==0.15.5 ruff check
env -u VIRTUAL_ENV uvx --offline --from ruff==0.15.5 ruff format --check
env -u VIRTUAL_ENV uvx --offline --from ty==0.0.78 ty check
git diff --check
```

原生組合 **12 passed**（38.85 秒）。單元／契約及既有 CLI↔MCP scoped 續接 **154 passed**（35.76 秒）。Ruff lint／format、ty 與 Git diff 檢查通過。

另以 `DRY_WORKER_TEST_NATIVE_AGY=1 .venv/bin/python -m pytest -q -rs tests/integration/test_agy_workspace_access_native.py` 檢查舊 workspace 路徑。既有 Agy scope 測試曾於 resume 回報 process-layer `worker_start_failed`，隔離重跑 **1 passed、1 skipped**；父版的同一 scope 測試亦通過。跳過的 live runtime 案例要求 dedicated login 與已安裝的 uv Python 目錄。新 Agy browser fixture 使用原生 stream-json／resume 握手及有界的 subprocess wait，獨立驗證權限，因本機曾在 Agy 關閉 stdio 後至程序結束前拒絕 process-group signal。

選用 PATH 上的上述版本，或以 `DRY_WORKER_TEST_BROWSER_CODEX`、`DRY_WORKER_TEST_BROWSER_CLAUDE`、`DRY_WORKER_TEST_BROWSER_AGY` 指定新 browser fixture 的原生 CLI 路徑。保留作業系統預設 pytest 暫存目錄，因強制 `--basetemp` 到 `/private/tmp` 會改變 Codex implicit workspace baseline 正對照。

待驗範圍包含其他版本或平台、有效企業管理政策、實際 Max 登入派工、原生 browser／web 同時啟用，以及以正式 Runner 接上 Docker driver 後的 CLI／MCP、取消與逾時回收。web／browser 的四種組合已在三家 adapter 的 start／resume 共 24 個 unit case 核對。

## TASK-005

- **CLI／MCP。** 實際 CLI 子程序及 FastMCP STDIO Tasks 以同一個 Runner、BrowserRound、shell launcher 和可控 driver 執行。驗證 CLI start → MCP resume、MCP start → CLI resume，兩組保有 workspace 與 session ID，各輪使用不同入口。兩次 attempt 的退出碼為 41、0，完整保留日誌和 ZIP。CLI JSON 成功只寫 stdout，CLI 文字將測試摘要寫到 stderr。MCP working task 可取消，wire 終態為 `cancelled`，等待本機 channel/staging 清除後第一筆 ZIP 仍可讀。[跨入口測試](../../tests/integration/test_browser_contract.py)
- **診斷。** 缺少映像、driver 準備失敗及 adapter 拒絕授權時皆未啟動 harness，測試結果為 `not_run`。驗證成功回覆但未執行、末次非零、driver 錯誤，以及 schema／原生 worker 失敗與測試結果並存。清理錯誤會留下獨立診斷。合成 fixture harness 核對實際 Worker JSON 中的 launcher，含空白、空參數與星號的測試 argv 由 Core 原樣送到 driver。
- **原生 Codex + Docker。** macOS 26.6.2 arm64、Codex 0.172.0、Docker Desktop 4.87.0／Engine 29.7.2、Playwright 1.58.0。loopback 模型從真正的 Worker JSON 讀取入口。原生 launcher 先在 Docker 觸發 Chromium 失敗，原生 `apply_patch` 修正 HTML，重跑通過。原生 resume 保留 session 與 workspace，用新入口再跑一次成功。三個 trace ZIP 均可讀。Runner 原生流程見 `git show d79b673:tests/integration/test_browser_runner.py`
- **實際容器清理。** 以 fixture harness 長時間執行第二筆測試，分別驗證取消、round timeout 和 shutdown。取消一輪時同一 Runner 的另一輪完成。清理前確認容器存在，清理後從仍存在的 host cwd 以獨立空白 Docker config 和同一 Unix socket 執行 `container inspect`，確認退出 1 並回報 `No such container`。入口及 staging 均移除，第一筆 Chromium trace 保留。初次測試重用已移除的 staging cwd，導致驗收探針本身回 FileNotFoundError；修正獨立查詢後通過。

```sh
.venv/bin/python -m pytest -q -rs --tb=short tests/unit \
  tests/integration/test_{browser_contract,cli,mcp,resume,worker_io}.py

DRY_WORKER_TEST_BROWSER_IMAGE=drydock-browser-probe:playwright-1.58.0 \
DRY_WORKER_TEST_BROWSER_NATIVE=codex,claude,agy \
  .venv/bin/python -m pytest -q -rs --tb=short \
  tests/integration/test_browser_{runner,runtime,isolation,native_policy,native_channels}.py

docker ps -a --filter 'name=drydock-browser-' --format '{{.Names}} {{.Status}}'
env -u VIRTUAL_ENV uvx --offline --from ruff==0.15.5 ruff check
env -u VIRTUAL_ENV uvx --offline --from ruff==0.15.5 ruff format --check
env -u VIRTUAL_ENV uvx --offline --from ty==0.0.78 ty check
git diff --check
```

單元與 CLI／MCP 回歸 **235 passed**（5 分 42 秒）。Docker、原生 scope 與 Runner 組合 **25 passed**（52.78 秒），沒有跳過案例。Ruff 0.15.5 lint／format、ty 0.0.78 與 Git diff 檢查通過，Docker 查無殘留瀏覽器測試容器。

本輪 native + Docker 的正式 Runner 證據涵蓋 Codex 與本機模型 stub。Claude／Agy 的權限來自 TASK-004 原生 fixture，CLI／MCP 跨入口與取消線路由 TASK-005 fixture 驗證。使用正式模型與各原生 backend 經入口到 Docker 的其餘組合、不同平台與企業政策仍待驗。

## TASK-006

驗收環境為 macOS 26.6.2 arm64、CPython 3.14.8、Docker Desktop 4.87.0／Engine 29.7.2、Playwright 1.58.0，使用 TASK-003 的已載入本機映像。每筆通過或測試失敗的正常 attempt 均核對 `output.log` 及可讀的 Chromium `artifacts/trace.zip`，ZIP 內有 `.trace` 記錄。瀏覽器 stdout 的 `LOGIN=Login broken`／`LOGIN=Login ready` 對應退出 1／0。測試自己建立及清理隔離 profile；以下 repo 測試可重現結果。

| 版本與入口 | 派工與實際命令 | 預期／實際 |
| --- | --- | --- |
| Codex 0.172.0，原生 Runner start／resume | Responses API loopback，`web=true`，`node login.cjs`；用原生 `apply_patch` 修正 HTML | start `[1,0]`，resume `[0]`，皆符合；續接嘗試舊 shell launcher 得 `No such file or directory`，只有新入口產生 attempt。 |
| Claude Code 2.1.335，原生 Runner start／resume | Messages API loopback，`web=true`，`node login.cjs`；用原生 `Edit`。測試用合成個人 Pro metadata 通過帳號 gate | start `[1,0]`，resume `[0]`，皆符合；原生 shell、檔案工具與 Docker 使用正式程式路徑。 |
| Agy 1.5.22，原生 Runner start／resume | Gemini API loopback，`web=true`，`node login.cjs`；用原生 `write_file` 改寫 HTML | start `[1,0]`，resume `[0]`，皆符合；原生 sandbox 下觸發實際 Docker 測試。 |
| wheel 0.3.0，CLI start → MCP resume | fixture Claude 2.1.332，實際安裝的 CLI／STDIO；checkout A `["node","login.cjs"]` → checkout B `["/bin/sh","run.sh","spaced arg","","*"]` | 兩輪皆 `[1,0]`、harness exit 0，保留相同 workspace／session。B 的 `INSTALLED_B_ARGV_OK` 實證參數邊界；每輪兩個 trace。 |
| wheel 0.3.0，MCP start → CLI resume | 同樣 fixture、兩個 checkout 及命令；另執行省略 browser 的 MCP 派工 | 兩輪皆 `[1,0]`、harness exit 0，B 的 argv 日誌及 traces 齊全；普通派工無 `browser_test`。 |
| wheel 0.3.0，CLI 與 MCP 政策拒絕 | fixture 注入 adapter refusal，登入及原生政策不需要使用真實帳號 | 兩個入口得到相同 `browser_policy_unavailable`，`not_run` 與空陣列。CLI exit 1，MCP Tasks 終態交付失敗結果，harness 啟動次數為零。 |
| 實際 Docker 缺 Chromium | 有 Node 24.13.0 的衍生映像移除 `/ms-playwright`；請求 `["node","login.cjs"]` | 準備回 `browser_runtime_unavailable`，指出 Chromium 缺失。harness 啟動次數為零，`not_run` 與空陣列。 |
| fixture Runner 取消／逾時／shutdown | 實際 Docker，`/bin/sh run.sh` 先完成 Chromium，再讓第二筆等待 | 第一筆 exit 0 與可讀 trace；第二筆 `cancelled` 或 `timed_out`、exit null；Docker 回 `No such container`。MCP Tasks 取消也驗證既有 artifact 可用。 |

未驗組合包括三家原生 harness 各自經安裝的 CLI／MCP 派工、真實遠端模型及企業管理策略、其他平台／版本與不同 Chromium 執行檔分佈。測試輪全程以 Docker OCI 隔離及 Chromium fixture 的無內建 sandbox 模式執行。TASK-001 記錄的實際 kernel 子掛載與一般專案類型限制仍適用。Chromium 預檢只確認映像版本指令與動態執行環境，應用與測試框架是否就緒由實際 attempt 驗證。原生 Runner 與 Docker見 `git show d79b673:tests/integration/test_browser_runner.py` · [安裝後入口與診斷](../../tests/integration/test_browser_contract.py) · [安裝後 skill catalog](../../tests/integration/test_mcp_skills.py)

先照 TASK-001 準備已載入的正對照映像。從 repo 根目錄重建離線 wheel 和負對照映像，並用新 venv 執行安裝後的 console script。

```sh
scratch="$(mktemp -d /private/tmp/drydock-browser-wheel.XXXXXX)"
uv build --offline --wheel --out-dir "$scratch/dist"
uv venv --python "$PWD/.venv/bin/python" "$scratch/venv"
uv export --offline --frozen --no-dev --no-emit-project --no-hashes \
  --output-file "$scratch/requirements.txt"
uv pip install --offline --python "$scratch/venv/bin/python" \
  -r "$scratch/requirements.txt" "$scratch"/dist/*.whl

docker build --pull=false --network=none -t drydock-browser-probe:no-chromium - <<'EOF'
FROM drydock-browser-probe:playwright-1.58.0
RUN rm -rf /ms-playwright && node --version
EOF

DRY_WORKER_TEST_WHEEL_VENV="$scratch/venv" \
DRY_WORKER_TEST_SKILLS_WHEEL="$scratch/venv/bin/dry-worker" \
DRY_WORKER_TEST_BROWSER_IMAGE=drydock-browser-probe:playwright-1.58.0 \
DRY_WORKER_TEST_NO_CHROMIUM_IMAGE=drydock-browser-probe:no-chromium \
DRY_WORKER_TEST_BROWSER_NATIVE=codex,claude,agy \
DRY_WORKER_TEST_NATIVE_CODEX=1 DRY_WORKER_TEST_NATIVE_CLAUDE=1 \
  .venv/bin/python -m pytest -q -rs --tb=short

docker ps -a --filter 'name=drydock-browser-' --format '{{.Names}} {{.Status}}'
uvx --offline --from ruff==0.15.5 ruff check
uvx --offline --from ruff==0.15.5 ruff format --check
uvx --offline --from ty==0.0.78 ty check
git diff --check
```

完整 suite **345 passed、6 skipped**（913.48 秒）。跳過 Agy detached auth 拒絕兩案、Agy 舊 scope loopback 一案、需專用登入與 uv Python 目錄的 Agy live runtime 一案，以及另行 opt-in 的舊 native I/O 兩案。TASK-006 的三家原生 Docker、wheel CLI／MCP 與缺 Chromium 案例均有執行。

聚焦驗證 `tests/integration/test_browser_runner.py`、兩項 wheel 檢查（`test_installed_browser_cli_and_mcp` 與 `test_installed_wheel_skill_catalog`）、`tests/unit/test_browser_docker.py` 為 **15 passed**。補上的 wheel CLI／MCP 政策拒絕斷言獨立重跑為 **1 passed**。以 `python -I` 確認從新 venv 載入 runtime 和 MCP 模組，wheel 內 launcher 與來源完全一致、追加參數退出 64。安裝後 MCP 提供的 skill 與 CLI／MCP reference 亦逐位元核對。Ruff、ty、Git whitespace 檢查通過，使用 `sh -n` 與 JSON parser 檢查文件範例。Docker 查無殘留 browser 測試容器。

## TASK-007

在 macOS arm64 實測 host 子程序。Docker daemon 未啟動，沒有使用映像設定。測試確認裸 PATH 指令及 worktree 相對入口都在實際 checkout 執行，保留空白、空參數、字面星號、host 環境和專案中的符號連結依賴。實際 launcher 兩輪得到 1、0，日誌截斷限制為 8 KiB，並列出持久目錄裡的一般產物，略過連結。

實測無效／重送請求、多餘 launcher 參數、缺少入口、spawn 失敗與 channel 撤銷。測試程序收到 SIGTERM 時，launcher 與 attempt 的退出碼皆為 143。取消、round timeout、啟動後尚未交出 handle 及正常退出都回收當輪程序群組。測試在日誌已出現 started 後觸發取消，驗證原日誌仍可讀，且同時進行的另一輪仍可讀取獨立的 host loopback 服務。啟動競態由測試 gate 控制，process group 與 socket 都是真實資源。

```sh
DRY_WORKER_TEST_BROWSER_NATIVE=codex,claude,agy .venv/bin/python -m pytest -q -rs --tb=short \
  tests/integration/test_browser_{runtime,contract,native_policy,native_channels}.py \
  tests/unit/test_browser_adapter_policy.py
```

**67 passed**（67.23 秒）。Ruff、ty、Git diff 檢查通過。CLI start／resume help 及 MCP 工具描述均說明 host 執行。三家原生版本為 Codex 0.172.0、Claude Code 2.1.335 和 Agy 1.5.22；以原生 harness、localhost 模型 stub 與簡單 host test command 核對入口權限。這輪的程序生命週期驗收使用可控專案測試程式，真正 Chromium 與安裝入口見 TASK-008。

## TASK-008

PR 的 Ubuntu CI 使用 Playwright 安裝 headless Chromium 及 Linux 系統依賴，再從當次建置的 wheel 執行 CLI／stdio MCP 測試。此案例使用 fixture worker 與真正的 host 瀏覽器。三家原生 worker 案例以 `DRY_WORKER_TEST_BROWSER_NATIVE` 個別啟用，由下列 macOS 驗收覆蓋。Ubuntu 的 fixture 結果只驗證共用 runner 與派工介面。

實測 macOS arm64、Python 3.14.8、wheel 0.3.0、專案 Playwright 1.65.3 及 host Chromium headless shell 156.0.8078.4。Docker daemon 未啟動。測試從現有 host cache 指定 Chromium，Drydock wheel 只安裝派工端的套件。每筆瀏覽器 attempt 核對 `output.log` 的實際 cwd、argv 與 `LOGIN=Login broken`／`LOGIN=Login ready`，並解開 `artifacts/trace.zip` 確認含可讀的 `.trace` 檔案。

| 入口與 worker | Test argv／實際範圍 | 觀察結果 |
| --- | --- | --- |
| 正式 Runner，Codex 0.172.0 | `[<project Python>, "browser_site.py"]`；原生 Codex、Responses localhost stub、真正 Chromium 及專案 loopback 頁面 | 同輪 `[1,0]`，原生 `apply_patch` 修改 HTML，worker 收回兩次日誌；續接 `[0]`，同 session／workspace、新入口，省略 browser 後普通回覆。 |
| 正式 Runner，Claude Code 2.1.335 | 同一 test argv；原生 Claude、Messages localhost stub 及合成個人 Pro gate metadata，真正 Chromium | 同輪 `[1,0]`，原生 `Edit` 修正按鈕結果；續接 `[0]`，同 session／workspace、新入口，省略 browser 後普通回覆。 |
| 正式 Runner，Agy 1.5.22 | 同一 test argv；原生 Agy、Gemini localhost stub、真正 Chromium | 同輪 `[1,0]`，原生 `write_file` 修正按鈕結果；續接 `[0]`，同 session／workspace、新入口，省略 browser 後普通回覆。 |
| 安裝 wheel，CLI start → STDIO MCP resume、STDIO MCP start → CLI resume | Claude fixture harness、真實 host runner 及 Chromium。checkout A `[<project Python>, "browser_site.py", "a"]`；checkout B `["./test-e2e", "spaced arg", "", "*"]`。兩者連到同一個預先啟動的 host loopback 服務的不同路徑。 | 四輪均 `[1,0]`，各續接保留原 session／workspace，shell wrapper 與日誌核對 B 的參數邊界。普通 MCP 派工結果省略 `browser_test`。實測缺少執行權限回 `browser_runtime_unavailable`；fixture 模擬原生政策拒絕回 `browser_policy_unavailable`。兩個入口診斷一致、`not_run`、worker 零啟動。 |
| Reviewer 獨立驗收，互動 Claude Code 2.1.335 → 安裝 wheel 的 Drydock stdio MCP → 原生 Codex 0.172.0 | macOS 互動 PTY，main 與 worker 模型各由 localhost stub 提供，使用專用 profile、真實本機 Chromium 頁面操作。 | MCP start `[1,0]`、resume `[0]`，task IDs 不同、session／workspace 相同，worker 收到測試輸出和 traces。另以一次性的 `claude -p` 呼叫，該 host 模式未宣告 Tasks，實際得到 `-32021`、worker 零啟動。屬 reviewer 提供的原生 host 證據。 |

[原生 worker／wheel fixture](../../tests/integration/test_browser_host_acceptance.py) · [取消、signal 與 host 程序群組](../../tests/integration/test_browser_runtime.py) · [原生跨輪政策](../../tests/integration/test_browser_native_policy.py)

本輪沒有使用正式遠端模型，也沒有把三家原生 worker 各自與每個入口交叉重跑。企業政策、其他 CLI 版本／平台及自行脫離 session 的服務回收維持未驗；專案負責脫離 session 的 daemon。互動 MCP host 驗收來自 reviewer，repo 裡的 wheel stdio 測試由 wire client 執行。

移除帳號前置檢查後，已另外重跑原生 Claude worker 案例。Claude Code 搭配本機 Messages stub，未注入訂閱方案，完成同輪失敗、修改、重跑及續接，瀏覽器退出碼依序為 `[1, 0]`、`[0]`。

從乾淨 revision 複製發佈來源。執行 pytest 的專案 Python 需事先裝好 Playwright 與可用的 Chromium。若使用 Playwright 預設 cache，省略 `DRY_WORKER_TEST_BROWSER_EXECUTABLE`；本次指定本機既有的 headless shell 路徑。若 PATH 的 worker 版本不同，設定對應的 `DRY_WORKER_TEST_BROWSER_CODEX`／`CLAUDE`／`AGY` 路徑。

```sh
scratch="$(mktemp -d /private/tmp/drydock-task008.XXXXXX)"
mkdir "$scratch/source"
git checkout-index --all --prefix="$scratch/source/"
uv build --offline --wheel --out-dir "$scratch/dist" "$scratch/source"
uv venv --python "$PWD/.venv/bin/python" "$scratch/venv"
(cd "$scratch/source" && uv export --offline --frozen --no-dev --no-emit-project --no-hashes \
  --output-file "$scratch/requirements.txt")
uv pip install --offline --python "$scratch/venv/bin/python" \
  -r "$scratch/requirements.txt" "$scratch"/dist/*.whl

DRY_WORKER_TEST_HOST_BROWSER=1 \
DRY_WORKER_TEST_BROWSER_NATIVE=codex,claude,agy \
DRY_WORKER_TEST_WHEEL_VENV="$scratch/venv" \
DRY_WORKER_TEST_SKILLS_WHEEL="$scratch/venv/bin/dry-worker" \
  .venv/bin/python -m pytest -q -rs --tb=short tests/unit \
  tests/integration/test_browser_*.py tests/integration/test_mcp_skills.py
```

最終 wheel 的單元／browser／MCP skill 回歸 **183 passed**（151.83 秒）。三家原生 Chromium 加 wheel dispatch 和 wheel skill catalog 的定向重跑 **5 passed**（64.90 秒）。另以實際 SIGTERM 驗證 launcher 與序列化 JSON 均回 143，**1 passed**。先前使用文件修正前的 wheel 跑同一組時，只有已安裝 skill bytes 比對失敗；依最終 index 重新建置、乾淨安裝後通過。Ruff、ty、Git whitespace、plugin distribution 檢查與文件範例的 shell／JSON 語法檢查皆通過。
