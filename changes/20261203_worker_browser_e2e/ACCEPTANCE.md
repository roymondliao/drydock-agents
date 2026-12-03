# Browser E2E 驗收

## TASK-001

實測環境為 macOS 26.6.2（25G83）arm64、Docker Desktop 4.87.0（236836），Docker CLI／Engine 29.7.2、Engine 平台 linux/arm64。使用 Python 3.14.8。容器探針和三家的原生 channel 探針各自執行，正式 Drydock 派工接線留待後續任務。

## Docker 與 Chromium

- 已本機載入的基礎映像 `mcr.microsoft.com/playwright:v1.58.0-noble` 為 `sha256:710364853ee652f2add3cb962d26efbee3318950b8aac5b63ee7e23fd2b64edc`。把快取的 Playwright 1.58.0 JS 加進映像後，實測固定使用 `sha256:052bbc14aa014498a433de6089aa42774fe6cac4fe299fa5540efdb98365ed5f`（linux/arm64）。Chromium 為 145.0.7632.0。
- 容器以 UID/GID 1000、零有效 capabilities、`no-new-privileges`、唯讀根檔案系統和私有 tmpfs 執行。專案快照唯讀掛至 `/worktree`，也是實際 cwd，空的產物目錄另掛至 `/artifacts`。兩個 bind 都停用遞迴掛載。Chromium 使用 Playwright 的 `chromiumSandbox: false`；本輪量測的是 OCI 邊界。
- Host HTTP 對照服務從主機的 `127.0.0.1` 可讀，也從只執行映像內探針、沒有專案掛載的 bridge 正對照容器讀到 `HOST_CONTROL_REACHABLE`。在兩個 `--network=none` attempt，只有 loopback 具有位址且沒有 IPv4 路由表項目。對 host 的 loopback 同 port、從 bridge 驗證可達的數字 IP（本機為 `192.168.65.254`）和 `host.docker.internal` 分別得到 `ECONNREFUSED`、`ENETUNREACH`、`EAI_AGAIN`。Chromium 仍連到容器自己的 app 並點擊登入按鈕。
- 主動向根檔案系統和 `/worktree` 寫入得到 `EROFS`，`/tmp` 和產物可寫。`/var/run/docker.sock`、專案內的 socket 和 profile 路徑皆不存在，mountinfo 也沒有 `/worktree` 子掛載。快照拒絕測試在 host 建立真實的 UNIX socket、含合成憑證的目錄、指向 host 檔案的符號連結，以及一般檔案的硬連結。四種輸入都在快照建立及 Docker 呼叫前遭拒。[容器與快照測試](../../tests/integration/test_browser_isolation.py) · [Playwright 測試](../../tests/fixtures/browser_e2e/login.cjs)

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
