# Drydock Agents 本機檢驗（Phase 1–4）

在 repo 根目錄執行。下文的「原生」指實際啟動 harness CLI。真實對話與 host 派工沿用本機登入，會使用帳號額度。串流中斷與沙箱邊界測試則使用本機模型端點，可以控制斷線時機並觀察 CLI 的行為。

## 2026-11-28 檢驗摘要

Phase 2 的續接（`617e6a6`）與 Phase 3 的中斷交接（`6ac8016`）已通過驗收。Phase 4 的 Codex worker（`311366f`）也已通過驗收。三個 host 中，Claude Code 與 Codex 完成兩輪派工，agy 尚未完成。

Reviewer 在 Phase 4 實作版本開啟兩個原生 CLI 測試旗標後重跑全套，**73 項通過**（155.31 秒）。Ruff、ty 與提交前檢查均通過。下表另外記錄使用者實際派工時會走到的 host 路徑。

| 實際 host → worker | 方法與觀察 | 結果 |
| --- | --- | --- |
| Claude Code → Codex | CLI-only bundle 由原生 `--plugin-dir` 載入。從 Skill 與 Bash 的工具紀錄比對兩輪完整 JSON、同一個 session 與 workspace。另測真實 MCP 完成通知。 | 通過 |
| Codex → Claude Code | 新的 Codex host 讀取暫存 profile 已安裝的派工 skill，以 CLI 完成兩輪。這次的正式登入實測確認了讀檔與派工。不同 profile 的自動 catalog 發現另以原生 `debug prompt-input` 核對。原生 Codex app-server 的 MCP 呼叫另測得到 `-32021` 與背景 CLI 指引。 | 通過 |
| agy → 本機 backend | 既有登入能回答簡短問題。已安裝的 plugin 在新對話中被讀取，CLI discovery 成功。普通沙箱內，Codex 讀取 `~/.codex/config.toml` 收到 `Operation not permitted`，Claude 執行檔則無法由該 shell 的 PATH 找到。工作區 MCP 探測使用協定 2026-07-28，當次 client 能力沒有 Tasks，實際工具呼叫先被 host 的原生權限拒絕。 | skill 與 discovery 通過。預設沙箱下的兩輪真實派工受阻 |
| CLI／支援 Tasks 的 STDIO client → 兩個 backend | 分別檢查原生 start、resume、本輪工具、失效 ID 與工作檔案。 | 通過 |

同一台機器，同一個帳號，就可能因發起派工的 host 或啟動模式得到不同結果。表中的 agy 指 main-agent host。它自身的登入已確認有效。原生 host 測試記錄與安裝方式見 [Phase 4 驗收](../changes/20261126_phase_04_host_backend_dispatch/ACCEPTANCE.md)與[plugin 安裝說明](../plugins/README.md)。

## 安裝與辨識 backend

```sh
uv sync --locked
export PATH="$PWD/.venv/bin:$PATH"
.venv/bin/dry-worker backends --json
```

核對每列的 `installed`、`available` 與 `reason`。這台機器上的 Claude Code 和 Codex 應可派工。agy 在 Phase 4 作為 main-agent host，安裝了 agy CLI 時，worker discovery 應仍回報 `adapter_missing`。Runner 沿用 harness 的本機登入與原生權限。

## 親自走一次首輪與續接

以下指令使用 zsh 或 bash，將輸出固定留在這次檢驗的暫存目錄。把 `backend` 改為 `codex` 後重跑，即可比較兩個 backend。兩次派工都透過實際 CLI。

```sh
backend=claude
review_dir=$(mktemp -d)
export DRY_WORKER_WORKSPACE_ROOT="$review_dir/workspaces"
worker="$PWD/.venv/bin/dry-worker"
first="$review_dir/first.json"
next="$review_dir/next.json"
printf '%s' '請記住本次活動預算 3179 元。用檔案工具建立 welcome.txt，內容只有「歡迎」，再簡短回答。' |
  "$worker" start --backend "$backend" --json > "$first"
session_id=$(.venv/bin/python -c 'import json,sys; print(json.load(open(sys.argv[1]))["session_id"])' "$first")
workspace=$(.venv/bin/python -c 'import json,sys; print(json.load(open(sys.argv[1]))["workspace"])' "$first")
printf '%s' '沿用剛才的預算，請說出確切金額，並給一個下雨天仍能進行的活動點子。' |
  "$worker" resume --backend "$backend" --session-id "$session_id" --workspace "$workspace" --json > "$next"
.venv/bin/python - "$first" "$next" <<'PY'
import json, sys
from pathlib import Path

first, next_round = [json.loads(Path(p).read_text()) for p in sys.argv[1:]]
assert first["status"] == next_round["status"] == "completed"
assert first["session_id"] == next_round["session_id"] and first["session_id"]
assert first["workspace"] == next_round["workspace"]
assert first["round"] == 1 and next_round["round"] is None
assert not next_round["web"]
assert "歡迎" in (Path(first["workspace"]) / "welcome.txt").read_text()
print(next_round["response"])
PY
```

人工核對回覆是否用到首輪的 **3179 元**，並回答雨備問題。預算只出現在首輪 prompt，檔案只寫「歡迎」。每輪程序都會退出，工作檔案仍在回傳的 workspace。若需要網頁工具，該輪明確傳入 `--web`。為避免改動原有 shell 設定，可以在新的終端分頁完成本頁驗收。

## 重跑自動化與原生驗收

從 repo 根目錄執行。第一條指令需要本機已安裝 Claude 與 Codex CLI，並允許測試在 loopback 監聽暫時連接埠。後兩條會呼叫已登入的 Claude。每個 driver 都接收一個尚未建立的工作目錄路徑。

```sh
DRY_WORKER_TEST_NATIVE_CLAUDE=1 DRY_WORKER_TEST_NATIVE_CODEX=1 .venv/bin/python -m pytest -q
acceptance_dir=$(mktemp -d)
.venv/bin/python tests/integration/session_acceptance.py "$acceptance_dir/phase2"
.venv/bin/python tests/integration/recovery_acceptance.py "$acceptance_dir/phase3"
```

| 階段 | 核對項目 | 合格證據 |
| --- | --- | --- |
| 1．首輪派工 | CLI 與 MCP 的共用 runner、原生 dry 行為、私有 workspace | 問題得到全文與原生 ID。工作檔案只來自 worker。使用者與專案 hooks 在 dry worker 停用。路徑規則在一般模式讀檔後出現，dry mode 讀同一檔後仍未進入模型請求。[Phase 1 驗收](../changes/20261126_phase_01_isolated_response/ACCEPTANCE.md) |
| 2．續接 | 原生 MCP start → CLI resume → MCP resume，第二輪只問首輪的一項細節 | 三輪同原生 ID、同 workspace、原檔仍可讀。兩次 MCP 呼叫各有獨立 taskId。失效 ID 回報 `session_unavailable`。不能進入原 workspace 時回 `workspace_unavailable`，原生程序未啟動。[Phase 2 驗收](../changes/20261126_phase_02_session_continuation/ACCEPTANCE.md) |
| 3．並行、中斷與交接 | 同一 backend 派出 A、B。先收 B。把從 B 選取的一項事實交給新 start | A、B、接手者有不同 session 和目錄。A 的 ID 失效時 B 仍可追問。Worker 寫檔後出錯時，runner 能交付退出事實及診斷。runner 突然退出時，host 看見程序退出或 EOF。重啟 MCP 服務後舊 handle 失效。由 main agent 明確攜帶已有原生資訊，才能再送一輪。[Phase 3 驗收](../changes/20261126_phase_03_recovery_handoff/ACCEPTANCE.md) |

MCP 自動化中的「取得結果」使用標準 `tasks/get`。要檢查取消，可跑以下 fixture 案例。它們只終止測試建立的子程序。

```sh
.venv/bin/python -m pytest -q tests/integration/test_mcp.py tests/integration/test_resume.py tests/integration/test_recovery.py
```

在可受理 Tasks 的 host，分別記錄受理 handle 與終態結果。在缺少該能力的 host，`list_backends` 仍可用，派工前收到 `-32021`，應包含缺少的擴充名稱與該操作的 CLI 替代指引。為驗證 MCP 而送的請求應保留拒絕結果。已取得 handle 的工作由 host 跟進到終態。

## Phase 4 的原生 worker 與 host

Codex worker 使用本機既有登入、模型及原生權限。這個 driver 會先用 CLI 派工，再用 MCP 續接。

```sh
.venv/bin/python tests/integration/codex_worker_acceptance.py "$acceptance_dir/phase4-codex"
```

核對 start 與 resume 的原生 ID、workspace、完整回覆與模型選項。Codex 在本版會讀取使用者層級的全域 `AGENTS.md`，結果會標記 `permissions.context_filter=partial`。合成設定的原生對照已確認 dry worker 會排除 workspace 的 `AGENTS.md`，也會停用該次有效設定中的自訂 MCP 端點。測試不需變更日常工作使用的全域指令檔。

要檢查發行物，可在一個新目錄產生 CLI-only 與附 MCP 註冊的兩種 bundle。

```sh
bundle_dir=$(mktemp -d)
.venv/bin/python plugins/package.py "$bundle_dir/with-mcp"
.venv/bin/python plugins/package.py "$bundle_dir/cli-only" --cli-only
agy plugin validate "$bundle_dir/with-mcp/plugins/agy" --strict --json
claude plugin validate "$bundle_dir/with-mcp/plugins/claude"
```

啟動 host 的 shell 必須能在 PATH 找到 `dry-worker`。agy 的 strict 驗證會在找不到執行檔時回報 warning 並以非零值退出。三個 host 都應沿用原本已登入的帳號。要隔離工作檔案，只需使用新的 cwd 和 workspace root。把 agy 指向空白的使用者 profile 會啟動該 profile 自己的登入流程。

已依[安裝說明](../plugins/README.md)準備好對應 host 的 plugin 後，可用下列 driver 直接驗證。參數依序為 host、原生執行檔、bundle 與新的證據目錄。agy 使用既有登入，並沿用啟動 host 時所採用的原生政策。若 shell 阻擋子程序，請保留 driver 的非零退出碼及診斷。

```sh
driver=tests/integration/host_plugin_acceptance.py
.venv/bin/python "$driver" claude "$(command -v claude)" "$bundle_dir/cli-only" "$acceptance_dir/host-claude"
.venv/bin/python "$driver" codex "$(command -v codex)" "$bundle_dir/cli-only" "$acceptance_dir/host-codex"
.venv/bin/python "$driver" agy "$(command -v agy)" "$bundle_dir/cli-only" "$acceptance_dir/host-agy" \
  --cwd "$PWD" --dry-worker "$PWD/.venv/bin/dry-worker" --backend codex
```

看結尾 JSON 的 `passed`、`skill_read`、`completed_rounds` 和 `same_binding`。通過須有實際工具紀錄，首輪與追問均完成、使用同一組 backend/session/workspace，且追問未重複提供首輪代號。僅收到 host 文字回覆或程序退出碼 0，仍可能只是回覆權限不足。可對既有輸出目錄加 `--verify` 重新解析原始工具紀錄。

## 真實 Claude host 的 MCP 完成通知

在已登入並支援 Tasks 的終端，從 repo 根目錄啟動下列 host。在接下來的 stdin 輸入一行 JSON 後保持輸入開啟，直到完成通知出現。這項檢驗使用 repo 的 STDIO 註冊，會實際呼叫 Codex worker。

```sh
CLAUDE_AUTO_BACKGROUND_TASKS=1 claude -p --input-format stream-json --output-format stream-json --verbose \
  --strict-mcp-config --mcp-config "$PWD/.mcp.json" --tools "" --allowedTools mcp__dry-worker__start
```

```json
{"type":"user","message":{"role":"user","content":"只用 dry-worker MCP start 一次，派給 codex，請它將字串 DRY123 倒過來。取得背景 handle 後等到完成，回覆 worker 的答案與原生 session ID。"}}
```

本次以 Claude Code 2.1.332 實測，先觀察到 `task_started`，稍後有 `task_notification`、`completed`，最後主對話拿到正確的隨機字串反轉結果與原生 session ID，僅建立一份 workspace。同版一次性 `claude -p "<prompt>"` 實測收到缺少 Tasks 的拒絕，worker 啟動數為零。判斷能力時要記錄 host 的呼叫模式。[Claude Code 的 MCP Tasks 條件](https://code.claude.com/docs/en/mcp#what-a-call-needs-to-become-an-mcp-task)

## 非互動 Codex 的 MCP 設定

Reviewer 用 Codex 0.172.0 的 `codex exec --skip-git-repo-check --json` 從 stdin 送同一份 prompt。合成 profile 裡配置一個名為 `demo` 的必要 STDIO MCP server，只記錄啟動與協定方法。本機模型端點在三次都給出完整回答。

| 單次 CLI 覆寫 | 原生 worker 觀察 |
| --- | --- |
| 使用原設定 | demo 啟動並收到 `initialize`、`tools/list`。 |
| `-c 'mcp_servers={}'` | demo 仍啟動並收到相同兩個請求。 |
| `-c 'mcp_servers.demo.enabled=false'` | demo 的啟動次數為零，模型正常回答。 |

已知名稱可以直接作為 exec 參數停用。為了支援每台機器各自設定的 server，adapter 先呼叫原生 `codex mcp list --json` 取得啟用的名稱，再為本次 worker 覆寫。主對話的 agy 不負責這項查詢。[Codex 設定參考](https://developers.openai.com/codex/config-reference) · [原生設定測試](../tests/integration/test_codex_native_dry.py)

另在已登入的 agy shell 直接執行 `codex exec`，省略 dry-worker 與 MCP 列舉，仍在模型呼叫前以退出碼 1 結束。此處 Codex 回報讀取 `~/.codex/config.toml` 時遭 `Operation not permitted`。兩種模式的合成測試與 agy 原生沙箱測試回答的是兩個問題：CLI 是否停用 MCP，以及子程序是否能讀取既有設定。

## Code review 與獨立重測

| 觀察 | 修正或查核結果 |
| --- | --- |
| Phase 2 的原 workspace 為 `0600`，CLI 將無法切入 cwd 誤報為 worker 啟動失敗 | 以相同權限重跑，現在派工前回報 `workspace_unavailable`，worker 沒有退出碼，原檔保留。修正後完整套件 54 項通過。 |
| Phase 3 的中斷與交接語意 | 真實 Claude 以隨機代號區分 A、B、接手者，反序取回並驗證互不混用。對執行中的 runner 送出 SIGKILL 以有界 fixture 驗證。Phase 3 完整套件 58 項通過。 |
| Codex 因串流中斷而報告一次 error，之後原生完成該輪 | 模擬端點第一條串流提早結束，第二條回覆成功。原生 CLI 退出碼為 0，最終結果交付完整文字，重連事件保留於 warnings。真實的終態失敗仍為 failed。[Codex 重連回歸測試](../tests/integration/test_codex_native_stream.py) |
| 原生 Codex 正在執行時取消或被終止 | 取消後本機模型端點觀察到連線結束。另在 worker 寫入 `produced.txt` 後對測試所啟動的 Codex 送出 SIGKILL，公開 CLI 回報 `worker_failed` 並保留檔案。用同一個原生工具驗證 workspace 內可寫、外部測試檔保持原樣，沙箱會拒絕此設定下的連線。[原生程序與沙箱測試](../tests/integration/test_codex_native_stream.py) |
| Codex 無法續接時原先提示檢查 Claude profile | 用不存在的原生 thread ID 重測，收到 `session_unavailable`，下一步指向該次派工的 backend。 |
| 逐輪授權與可用工具 | 同一 Codex 對話經 CLI → MCP → CLI 保留兩個隨機代號與 `note.txt`。另以 `web=true` 查 Python PEP 20，原生 JSONL 出現 `web_search` 並回傳標題及官方連結。 |
| 安裝後的發行物 | 使用 `uv build --offline --wheel` 成功建置 wheel，從 wheel 直接載入 backend discovery，驗證 Claude、Codex 與 agy 的派工狀態，以及隨附設定資源。 |

本次未納入選用的 Skills over MCP 發行實驗。手動 Git patch 工作流程與 agy worker adapter 各有獨立範圍。
