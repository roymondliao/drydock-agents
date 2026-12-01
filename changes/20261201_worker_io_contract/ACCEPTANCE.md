# Worker I/O 驗收紀錄

2026-12-01，macOS arm64，基準 `63282d7` 加本次工作樹修改。原生探針使用各自的暫存 HOME、專用 profile 與 workspace，模型端點只指向本機，憑證為合成常數。沿用 dry 設定及原生權限，Codex 探針使用 read-only sandbox，agy 保留 `mcp(*)` deny。

## 獨立 review 與修正

Reviewer 回報修正前 **21 項 fixture／Core 測試通過**，另有 **2 項原生 loopback 測試通過**，分別使用真實 Claude、Codex CLI 與本機模型替身。該輪尚未驗證 agy 原生成功終態。下方保留實作者在受限環境中的初次探針證據。

- P1 的回歸從 CLI JSON、CLI 純文字及 MCP 終態確認 Claude 只在 `result` 回報 API 401 時，診斷與答覆欄位皆遮蔽憑證。結構化成功答案及另有原生診斷時的真正部分答覆會保留原文。
- P2 的回歸從 CLI JSON 和 MCP 覆蓋 start、resume。即使答案格式合法，無效 UUID 仍回 `session_unavailable`，且 `session_id` 與 `structured_response` 為 null。原生執行失敗伴隨無效 ID 時保留主要診斷及退出碼。

```sh
uv run --no-sync pytest -q tests/integration/test_worker_io.py \
  -k 'redact_native_error_result_only or reject_unusable_native_binding'
uv run --no-sync pytest -q tests/unit tests/integration/test_worker_io.py \
  tests/integration/test_cli.py tests/integration/test_mcp.py tests/integration/test_resume.py
uv run --no-sync pytest -q tests/integration/test_worker_profiles.py -k profiles_cross_entry
```

實作者修正後的 Core 與公開入口套件 **116 項通過**，含 7 項新回歸。三家 backend 的跨入口 profile 回歸 **3 項通過**。Ruff、ty 與 `git diff --check` 通過。

此修正待獨立複驗。實作者重跑 Claude、Codex 的兩項原生 loopback 測試時，仍在 `127.0.0.1:0` 綁定階段收到 `PermissionError: [Errno 1] Operation not permitted`。該次環境未進入原生回合。

### 第二輪 review

Reviewer 確認原始 P2 binding 修正通過，並重現兩個公開入口問題。Claude 將結構化 401 訊息包進較長的 `result` 時，附加在同一行的憑證仍會外洩。MCP 收到未知欄位時由 FastMCP 提前回顯原始值，診斷與 CLI 不一致。

- Claude 依原生診斷的片段與 API 錯誤標記辨識 `result` 中需遮蔽的行。CLI JSON、文字與 MCP 回歸涵蓋前後加字的 401、非 API 的診斷，以及夾在真實部分答覆之間的錯誤行。成功答案與其他部分答覆行保留原文。
- MCP 使用 Core 模型發布工具輸入 schema。具備 Tasks 能力時，原始欄位由 Core 驗證，未知欄位得到與 CLI 相同的 `invalid_input` 和欄位路徑，且不回顯值。缺少能力仍先回 `-32021`。一般額外欄位與固定 schema 欄位都驗證為零次啟動，呼叫者提供的內部 `account_defaults` 也會被當作未知欄位拒絕。

```sh
uv run --no-sync pytest -q tests/integration/test_worker_io.py
uv run --no-sync pytest -q tests/unit tests/integration/test_cli.py \
  tests/integration/test_mcp.py tests/integration/test_resume.py \
  tests/integration/test_worker_onboarding.py tests/integration/test_mcp_skills.py
uv run --no-sync pytest -q tests/integration/test_worker_profiles.py \
  -k 'profiles_cross_entry or round_defaults or accepted_and_queued or invalid_worker_defaults'
```

第二輪實作者驗證共 **145 項通過、1 項跳過**。Worker I/O 公開入口 16 項通過，Core、CLI、MCP、resume、onboarding 與 skill 套件 121 項通過、1 項 wheel opt-in 跳過，profile 選定案例 8 項通過。Ruff、ty 與 `git diff --check` 通過。

第二輪修正待獨立複驗。原生結果沿用先前獨立 review 的 Claude／Codex loopback 證據，該輪尚未驗證 agy 原生成功終態。

### 第三輪 review

Reviewer 確認 P2 的未知欄位診斷、Tasks 能力拒絕與 binding 均通過，也確認單行 P1 已修正。實作者用 reviewer 的 fixture 重現剩餘問題。當 Claude 把憑證移到診斷後的下一行，舊版只有首行進入遮蔽流程，公開 `response` 仍帶憑證。

Claude 目前以原生診斷片段開始遮蔽，將緊接的既有憑證格式行併入同一診斷段。辨認到一般輸出行後結束該段。診斷證據同時取自 `errors` 與單一 `error` record，不另外增加錯誤訊息詞庫。新增六個案例，以 LF／CRLF 分別覆蓋字串錯誤、結構化錯誤與兩者並存。CLI 文字、CLI JSON 和 MCP 均比對輸出，確認診斷與答覆沒有測試憑證，前後的部分答覆及可區分的憑證範例保留原文。

```sh
uv run --no-sync pytest -q tests/integration/test_worker_io.py \
  -k diagnostic_credential_continuations
uv run --no-sync pytest -q tests/unit tests/integration/test_worker_io.py \
  tests/integration/test_cli.py tests/integration/test_mcp.py tests/integration/test_resume.py
PYTHONPATH="$PWD/tests/integration:$PWD/tests" uv run --no-sync pytest -c pyproject.toml \
  -q -p conftest /tmp/drydock-review-io3.yEdKBSns/test_review_io.py
```

Reviewer 的重現檔修正前為 1 通過、1 失敗，修正後 2 項都通過。相關套件 **126 項通過**，含六項新增公開入口回歸。Ruff、ty 與 `git diff --check` 通過。第三輪修正待獨立複驗，原生端的證據沿用先前 review。

### Authorization 標頭 review

Reviewer 確認第三輪原案例通過。新的重現檔顯示，`Request headers:` 夾在 401 與 `Authorization` 之間時，CLI 文字、CLI JSON 與 MCP 都會回傳合成 token。實作者在修正前重現三個入口的外洩。

Runner 在交付失敗結果前，使用共用規則遮蔽每一行明確 `Authorization` 標頭的值。標頭前可有中介行或空白。成功答案逐字保留，失敗中的非敏感文字、標頭名稱與換行也保留。四個新增公開入口案例覆蓋原始排列，以及帶中介行、空白、CRLF 和不同標頭大小寫的排列，兩者各驗成功與失敗。

```sh
uv run --no-sync pytest -q tests/integration/test_worker_io.py \
  -k authorization_header_redaction
uv run --no-sync pytest -q tests/unit tests/integration/test_worker_io.py \
  tests/integration/test_cli.py tests/integration/test_mcp.py tests/integration/test_resume.py
PYTHONPATH="$PWD/tests/integration:$PWD/tests" uv run --no-sync pytest -c pyproject.toml \
  -q -p conftest /tmp/drydock-review-diag.RuXCIIz2/test_headers.py \
  /tmp/drydock-review-io3.yEdKBSns/test_review_io.py
```

兩份 reviewer 重現檔合計 3 項通過。相關套件 130 項通過，含四項新增公開入口回歸。Ruff、ty 與 `git diff --check` 通過。此修正待獨立複驗，原生端的證據沿用先前 review。

### 獨立複驗與純文字 stdout 修正

Reviewer 重跑上述兩份獨立重現檔，共 3 項通過，包含帶中介標頭的 CLI 文字、CLI JSON 與 MCP 回覆。另以合成的非 JSON stdout 重現一條不同路徑：Claude 退出 1 並回傳以 `Failed to authenticate. API Error: 401` 開頭的診斷時，原先回報 `worker_output_invalid`，且 response 保留未遮蔽的測試用 API key。修正純文字診斷辨認後，三個公開入口都交付認證診斷並遮蔽該值。截斷的 JSON 若只是在回答內引用 401，仍保留部分原文及輸出格式診斷。

可在 repo 內重跑 `uv run --no-sync pytest -q tests/unit/test_claude.py tests/integration/test_worker_io.py`。本輪另以真實 Claude、Codex CLI 及 loopback 模型替身重跑兩項結構化首輪與續接測試，均通過。該輪尚未驗證 agy 的原生成功回合。

## agy 原生跨入口驗收

2026-12-01，macOS，agy 1.5.20。使用獨立暫存 HOME、保有 deny 的設定及本機 Gemini SSE 替身。測試 shim 只將合成 key 與 loopback URL 傳給原生執行檔；Drydock 照常執行 profile 選取、權限 preflight、程序啟動與結果驗證。未使用正式登入或雲端模型。

最初替身只傳文字 JSON。agy 要求模型呼叫 finish，最後把四段文字合併為 response；Core 正確拒絕了多個 JSON 物件。模型端請求顯示固定 schema 在 `finish.parametersJsonSchema`。直接原生探針確認以 functionCall 的 args 提交答案後，終態的 `structured_output` 是物件，另有文字 `response`。adapter 現在優先交付結構化物件，保留原生文字以供失敗診斷。開發時有一次探針送錯 finish 參數，逾時清理回報 EPERM；事後核對未見該測試殘留的 agy 程序。該次不計為成功。

公開入口測試首跑通過，另用 `--count=2 -k agy` 重複兩次均通過。agy 單元與整合 fixture 合計 21 項通過。CLI start 與 MCP Tasks resume 皆 completed、exit 0，兩輪共兩次模型請求；兩次收到的 finish 定義均等於 Core schema。MCP 沿用 CLI 回傳的 session ID 與 workspace，續接的模型上下文含首輪答案。已比對 Unicode、結尾換行、首輪空 artifacts 與第二輪宣告的路徑。artifacts 僅驗證回傳格式。

```sh
DRY_WORKER_TEST_NATIVE_IO=1 uv run --no-sync pytest -q \
  'tests/integration/test_worker_io_native.py::test_native_worker_io_start_and_resume[agy]'
```

## Fixture

完整預設套件 175 項通過，11 項 opt-in 跳過。其後補上的 agy preflight 回歸與受影響案例重跑 31 項通過，最後重跑單元套件 66 項通過。

```sh
uv sync --locked
DRY_WORKER_TEST_NATIVE_CLAUDE=0 DRY_WORKER_TEST_NATIVE_CODEX=0 \
  DRY_WORKER_TEST_NATIVE_AGY=0 DRY_WORKER_TEST_NATIVE_IO=0 \
  uv run --no-sync pytest -q -rs
uv run --no-sync python scripts/sync_plugin_distribution.py --check
git diff --check
```

針對本次契約可先跑 `uv run --no-sync pytest -q tests/unit tests/integration/test_worker_io.py`。Lint 與型別檢查使用 `uv run --no-sync pre-commit run --files <本次變更檔案>`，涵蓋 Ruff 與 ty。另通過 skill frontmatter 驗證與 lock check。

| 案例 | 本次接受條件與觀察 | 證據 |
| --- | --- | --- |
| Core Request／Response | 一份嚴格模型產生 schema 並驗證。多行 UTF-8、Markdown、原始空白、requirements 的順序皆保留。缺欄位、額外欄位、錯型別、半截 JSON、純文字、Markdown 圍欄均有對應診斷。格式正確的無關答案與虛構路徑原樣交付。 | `test_worker_contract.py`、`test_runner.py` |
| Claude fixture start／resume | 兩輪帶 `--json-schema`。只取終態的 `structured_output` 為候選。保留原生錯誤與部分答覆。 | `tests/fixtures/worker.py`、`test_resume.py`、`test_worker_io.py` |
| Codex fixture start／resume | 兩輪的 schema 檔由 Core 產生並在 session ID 與 stdin 標記之前帶入。最終 completed agent message 為候選，commentary 與未完成更新保留為可能的部分文字。成功重連仍有 warning。檔案權限為 0600。成功、crash、啟動失敗、逾時、取消後均無殘留 schema 檔或測試程序。 | `test_codex.py`、`test_runner.py`、`test_worker_profiles.py` |
| agy fixture start／resume | 兩輪帶 `--json-schema`。終態 `result.response` 分別覆蓋物件與 JSON 字串。resume 必須先核對原生 init ID 才送 prompt。錯誤 ID、終態 ID 矛盾與程序 crash 均不能交付結構化結果。 | `test_agy.py`、`test_agy_worker.py`、`test_worker_profiles.py` |
| CLI ↔ MCP STDIO | 兩個方向皆用原 binding 續接。CLI 結構化輸入與 MCP 欄位送出同一物件。類 JSON 的純文字仍原樣送入 task。兩個入口的無效請求零次啟動，缺欄位與原生失敗回相同診斷。格式合法的答非所問案例只有在明確 resume 後才計到第二次啟動。 | `test_worker_io.py`、`test_worker_profiles.py` |
| 既有相容性 | CLI stdin 到 EOF、純文字全文、退出碼、Tasks 拒絕與取消、STDIO EOF 程序回收、專用 profile、各輪 model/effort 設定。 | `test_cli.py`、`test_mcp.py`、`test_recovery.py`、`test_worker_profiles.py` |

另建 wheel 安裝到全新暫存 venv，從 checkout 外啟動已安裝的 MCP entry point。Skill、references 和已封裝模型清單的測試共 5 項通過。

```sh
wheel_dir=$(mktemp -d)
uv build --wheel --out-dir "$wheel_dir"
UV_PROJECT_ENVIRONMENT="$wheel_dir/venv" uv sync --locked --no-install-project
uv pip install --python "$wheel_dir/venv/bin/python" --no-deps "$wheel_dir"/*.whl
DRY_WORKER_TEST_SKILLS_WHEEL="$wheel_dir/venv/bin/dry-worker" \
  uv run --no-sync pytest -q tests/integration/test_mcp_skills.py
```

## 原生啟動與續接

本節記錄實作者初次探針。Reviewer 其後在可用的 loopback 環境通過 Claude 與 Codex 案例。

以下測試用真實 CLI 及本機模型替身。三個 loopback 測試均在 `ThreadingHTTPServer.bind(("127.0.0.1", 0))` 回 `PermissionError: [Errno 1] Operation not permitted`，還未啟動 native turn。測試內涵蓋 start/resume、原生終態與不同 artifact 清單。Codex 的 reconnect 案例也檢查模型端收到的輸出 schema。

```sh
DRY_WORKER_TEST_NATIVE_IO=1 DRY_WORKER_TEST_NATIVE_CODEX=1 \
  uv run --no-sync pytest -q --tb=short \
  tests/integration/test_worker_io_native.py \
  tests/integration/test_codex_native_stream.py -k 'not cancel and not worker-killed'
```

另以六次 detached 呼叫執行 adapter 建立的命令，將模型端點指向不可用的 `127.0.0.1:1`。這一步使用原生 CLI 驗證 argv 接受、可達的事件與故障邊界。它直接呼叫 adapter 的 dispatch 命令，略過生產入口的 preflight。

| 原生 CLI | 操作與 schema | 最後成功步驟與實際結果 | 初次探針未覆蓋 |
| --- | --- | --- | --- |
| Claude Code 2.1.333 | start，`--json-schema` | 接受參數，退出 1，輸出 `type: result` 與原生 session ID。原文 `API Error: Unable to connect to API (EPERM)`。 | 成功的 `structured_output` 欄位、全文和 artifacts |
| Claude Code 2.1.333 | resume，`--json-schema` | 使用 start 的原生 ID，錯誤終態回同一 ID，退出 1。同一 API 連線錯誤。 | 相同 binding 的成功追問與結構化欄位 |
| Codex 0.172.0 | start，`--output-schema <FILE>` | 接受參數，輸出 `thread.started` 與 `turn.started`。原文 `Reconnecting... waiting for network (Connection failed: error sending request)`。14 秒後回收，SIGTERM。 | 有成功終態的最終 agent message 與 schema payload |
| Codex 0.172.0 | resume，`--output-schema <FILE>` | 以 start 的 thread ID 續接，`thread.started` 回同一 ID，進入 `turn.started`。同一網路重連訊息，14 秒後回收，SIGTERM。 | 相同 binding 的成功終態與候選答案 |
| agy 1.5.20 | start，`--json-schema` | 啟動 native 程序，退出 1，未有 init／result。stderr 為 `Failed to start: listen tcp 127.0.0.1:0: bind: operation not permitted`。 | 真實 init ID、終態的 `result.response` 欄位與型別 |
| agy 1.5.20 | resume，`--json-schema` | start 沒有 ID，此次使用合成 UUID 探測啟動。退出 1，未有 init，遇到同一 loopback bind 錯誤。 | 以 start 的原生 ID 完成核對、送 prompt 和成功終態 |

本次 detached 探針的本機暫存目錄為 `/var/folders/zf/53_vy_7d3_1b9pd978s9vkl40000gn/T/drydock-native-io-sqgso412/`。其中 `offline_probe.py` 及各 backend 的 `start.stdout`、`start.stderr`、`resume.stdout`、`resume.stderr` 保留本次結果。可將探針複製到新的暫存目錄後以 `uv run --no-sync python <複製後的路徑>` 重跑。若暫存已清理，可重跑上列 repo 內的 opt-in 測試。
