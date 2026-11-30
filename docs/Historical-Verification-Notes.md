# Drydock Agents 歷史驗收筆記（Phase 1–5）

以下保留各次驗收當時的指令、程式、版本與觀察，包含舊的打包器路徑與 MCP 註冊方式。目前的重跑步驟見[開發者手動驗收](Developer-Manual-Testing.md)。

## 目前版本的驗證範圍

Phase 5 起，同一位 OS 使用者的 CLI 與 MCP 共用 `~/.drydock-agents/{claude,codex,agy}/`。本頁的「原生」表示實際啟動 harness CLI。使用正式帳號呼叫模型會使用該帳號額度；loopback 案例則將原生 CLI 接到本機測試模型服務。

| 驗證路徑 | Phase 5 已取得的證據 |
| --- | --- |
| Claude Code、Codex 的 CLI → MCP 與 MCP → CLI | 使用真實 CLI 與本機模型端點。兩個方向都沿用原生 session，第二個模型請求包含只在首輪出現的隨機代號。 |
| agy 隔離與續接 | 原生離線測試確認專用 HOME 排除日常 plugin，缺少認證的背景程序會退出。CLI／MCP 兩個方向的續接以測試替身驗證。 |
| 錯誤處理與回歸 | Code review 時開啟三個原生測試旗標，全套 102 項通過。之後新增的代理 HTTP 401 回歸案例也通過。 |
| 正式帳號待驗收 | Phase 5 尚未用三家已登入的專用 profile 驗證登入重用、到期後重新授權與雲端模型。agy 已登入專用 profile 的跨入口續接也待驗。 |

下方四個範例是目前版本的重跑步驟。本次用暫存 profile、真實 Claude CLI 與本機模型端點走過範例一至三，包含跨入口保存對話、原生 Write 工具寫檔及獨立執行數值測試。本機端點提供預設回答與程式碼，因此這次重跑驗到的是派工與驗收流程；正式模型產出的點子或程式碼要用相同條件另行判讀。範例四的 8 項免登入測試全數通過。[Phase 5 驗收紀錄](../changes/20261128_phase_05_worker_profiles/ACCEPTANCE.md)

## Phase 1–4 歷史驗收（2026-11-28）

Phase 2 的續接（`617e6a6`）與 Phase 3 的中斷交接（`6ac8016`）已通過驗收。Phase 4 已驗證 Codex 與 agy 兩種新增 worker 的原生派工與續接。三個 host 中，Claude Code 與 Codex 完成兩輪派工，agy host 尚未完成。

Reviewer 在加入 agy worker 後重跑完整回歸套件，**91 項通過**（174.31 秒）。Ruff 與 ty 也通過。agy 的合成權限測試使用免登入的替身，下表記錄當時沿用日常 profile 的派工結果。

| 實際 host → worker | 方法與觀察 | 結果 |
| --- | --- | --- |
| Claude Code → Codex | CLI-only bundle 由原生 `--plugin-dir` 載入。從 Skill 與 Bash 的工具紀錄比對兩輪完整 JSON、同一個 session 與 workspace。另測真實 MCP 完成通知。 | 通過 |
| Claude Code → agy | 新的 Claude host 載入 CLI-only plugin，從實際工具紀錄核對 skill、discovery、首輪派工及未重送代號的追問。兩輪均回傳 `HOST-3de202ad`，同一個 agy conversation 及 workspace。 | 通過 |
| Codex → Claude Code | 新的 Codex host 讀取暫存 profile 已安裝的派工 skill，以 CLI 完成兩輪。這次的正式登入實測確認了讀檔與派工。不同 profile 的自動 catalog 發現另以原生 `debug prompt-input` 核對。原生 Codex app-server 的 MCP 呼叫另測得到 `-32021` 與背景 CLI 指引。 | 通過 |
| agy → 本機 backend | 新對話讀取已安裝的 skill，並完成 CLI discovery。agy 1.5.19 host 可找到 agy worker，但原生沙箱拒絕子行程開啟 `~/.gemini/antigravity-cli/installation_id`，首輪未取得 session。派工給 Codex 時同一沙箱拒絕讀取 `~/.codex/config.toml`，Claude 則無法從該 shell 的 PATH 找到。另測 workspace MCP 時，工具呼叫遭 host 的既有權限拒絕。 | skill 與 discovery 通過。預設沙箱下的兩輪派工受阻 |
| CLI／支援 Tasks 的 STDIO client → Claude、Codex、agy | 逐一檢查原生 start、resume、失效 ID 與工作檔案。agy 另以 MCP → CLI → MCP 驗證同一份檔案和兩個隨機代號。 | 通過 |

表格左側的 agy 是發起派工的 main-agent host，右側的 agy 是由 runner 啟動的 worker。兩個方向使用各自的啟動環境。原生 host 測試記錄與安裝方式見 [Phase 4 驗收](../changes/20261126_phase_04_host_backend_dispatch/ACCEPTANCE.md)與[plugin 安裝說明](../plugins/README.md)。

## 安裝與辨識 backend

```sh
uv sync --locked
export PATH="$PWD/.venv/bin:$PATH"
.venv/bin/dry-worker backends --json
```

核對每列的 `installed`、`available` 與 `reason`。`available: true` 表示 runner 找到執行檔且已有 adapter，登入要在派工時另行確認。執行範例一至三前，先為要測的 backend 完成一次原生設定。[專用 worker profile 設定指引](./Worker-Profiles.md)

在 repo 根目錄的同一個 bash 或 zsh 分頁先執行以下設定。切換 backend 時把 `claude` 改為 `codex` 或 `agy`。暫存目錄保存本次驗收的 JSON 與工作檔，`config_dir` 則應一直指向選定 backend 的專用 profile。

```sh
backend=claude
worker="$PWD/.venv/bin/dry-worker"
py="$PWD/.venv/bin/python"
review_dir=$(mktemp -d)
export DRY_WORKER_WORKSPACE_ROOT="$review_dir/workspaces"

# 從成功結果讀取欄位；遇到失敗就顯示 runner 提供的診斷。
result_field() {
  "$py" - "$1" "$2" <<'PYFIELD'
import json, sys
from pathlib import Path
result = json.loads(Path(sys.argv[1]).read_text())
if result.get("status") != "completed":
    raise SystemExit(json.dumps(result.get("error") or result, ensure_ascii=False))
print(result[sys.argv[2]])
PYFIELD
}
```

每次派工先看 CLI 退出碼；非零時依 stderr 或 JSON 的 `error.remedy` 處理，再重跑該案例。`warnings` 補充工具限制。`status=completed` 表示 worker 已交回回答，任務內容另依各例的合格條件判讀。

## 範例一｜單次詢問：取得可以直接採用的點子

```sh
printf '%s' '四位同事午休只有 20 分鐘，預算為零，而且下雨。請提兩種室內活動，各說明第一步。不用查網路或寫檔。' |
  "$worker" start --backend "$backend" --json > "$review_dir/ideas.json"
result_field "$review_dir/ideas.json" response
result_field "$review_dir/ideas.json" config_dir
result_field "$review_dir/ideas.json" session_id
```

**通過條件**：退出碼 0、原生 session ID 非空、`config_dir` 對應選定 backend。人工閱讀全文，確認兩個點子都適合四人、室內、零預算、20 分鐘內完成，並各有可執行的第一步。這個案例的交付物就是回答本身。

## 範例二｜多次詢問：CLI → MCP → CLI

首輪只在 prompt 裡提供一個隨機代號及預算。第二輪用支援 Tasks 的 STDIO client 問雨備方案，不重送兩項資料。這個 client 直接啟動 repo 的 MCP 服務，不需要安裝 host plugin。

```sh
label=$("$py" -c 'from uuid import uuid4; print("PICNIC-" + uuid4().hex[:10])')
printf '我們四人要辦迎新，活動代號是 %s，預算 3179 元。請提一個戶外方案。只用對話記住代號與預算，不寫檔。' "$label" |
  "$worker" start --backend "$backend" --json > "$review_dir/first.json"

PYTHONPATH="$PWD/tests/integration" "$py" - "$worker" "$review_dir" "$label" <<'PYRESUME'
import asyncio, json, sys
from pathlib import Path
from tasks_stdio import mcp_stdio

worker, directory, label = sys.argv[1:]
root = Path(directory)
first = json.loads((root / "first.json").read_text())
assert first.get("status") == "completed" and first["session_id"], first.get("error")
binding = {key: first[key] for key in ("backend", "session_id", "workspace")}

async def verify():
    async with mcp_stdio([worker], root) as mcp:
        handle = await mcp.call_task("resume", **binding,
            task="下雨了。請說出上一輪的活動代號和數字預算，改提一個預算內的室內方案。")
        terminal = await mcp.terminal(handle, timeout=first["timeout_s"] + 30)
    follow = terminal["result"]["structuredContent"]
    (root / "follow.json").write_text(json.dumps(follow, ensure_ascii=False))
    assert follow.get("status") == "completed", follow.get("error")
    assert all(follow[key] == value for key, value in binding.items())
    assert follow["config_dir"] == first["config_dir"]
    assert label in follow["response"] and "3179" in follow["response"].replace(",", "")
    print(handle["taskId"], follow["response"])

asyncio.run(verify())
PYRESUME
```

第三輪從 MCP 結果讀回原生 session ID 與 workspace，改由 CLI 追問剩餘預算。這次只提供新支出。

```sh
session_id=$(result_field "$review_dir/follow.json" session_id)
workspace=$(result_field "$review_dir/follow.json" workspace)
printf '%s' '沿用上輪的室內方案。已付訂金 249 元，請報出活動代號及剩餘預算（用數字），再說下一步。' |
  "$worker" resume --backend "$backend" --session-id "$session_id" --workspace "$workspace" --json > "$review_dir/final.json"
"$py" - "$review_dir" "$label" <<'PYFINAL'
import json, sys
from pathlib import Path
root = Path(sys.argv[1])
first, last = [json.loads((root / name).read_text()) for name in ("first.json", "final.json")]
assert last.get("status") == "completed", last.get("error")
assert all(first[key] == last[key] for key in ("backend", "session_id", "workspace", "config_dir"))
assert sys.argv[2] in last["response"] and "2930" in last["response"].replace(",", "")
print(last["response"])
PYFINAL
```

**通過條件**：三輪的 backend、原生 session ID、workspace 與 profile 相同。第二輪提出預算內的室內方案；第三輪沿用它，報出相同代號及正確餘額 **2930 元**。MCP 的 `taskId` 用來取回第二輪結果，CLI 續接使用的是原生 `session_id`。

<a id="knn-example"></a>

## 範例三｜程式開發：實作一維 k 近鄰迴歸

從新的 `start` 派一個小需求。資料不必上網下載，驗收只需 Python 標準函式庫。

```sh
"$worker" start --backend "$backend" --json > "$review_dir/ml.json" <<'TASK'
請在本輪 workspace 建立 knn.py，實作一維 k 近鄰迴歸函式 predict(xs, ys, query, k=3)。
xs 與 ys 是等長的非空數值列表。取與 query 絕對距離最近的 k 筆，回傳其 ys 的算術平均。
距離相同時，原輸入索引較小者優先。xs 可以未排序。
若 xs 為空、長度不同或整數 k 不在 1 到樣本數之間，拋出 ValueError。
只用 Python 標準函式庫。請實際寫入檔案，再簡短說明如何呼叫。
TASK
ml_workspace=$(result_field "$review_dir/ml.json" workspace)
cat "$ml_workspace/knn.py"
```

檢閱產物後，從同一分頁對回傳的檔案執行驗收。查詢點與測試資料只在驗收端提供。

```sh
"$py" -I -B - "$ml_workspace/knn.py" <<'PYKNN'
import importlib.util, math, sys
from pathlib import Path

source = Path(sys.argv[1])
assert source.is_file(), source
spec = importlib.util.spec_from_file_location("worker_knn", source)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
predict = module.predict

# 未排序輸入、預設 k=3。距離最近三筆的標籤是 8、11、2。
assert math.isclose(predict([9, 0, 4, 5], [99, 2, 8, 11], 4), 7)
# 等距且 k=1，選原輸入的第一筆。k=2 時兩筆都參與平均。
assert predict([6, 2], [20, 10], 4, 1) == 20
assert math.isclose(predict([6, 2], [20, 10], 4, 2), 15)
for xs, ys, k in [([], [], 1), ([1], [], 1), ([1], [2], 0), ([1], [2], 2)]:
    try:
        predict(xs, ys, 0, k)
    except ValueError:
        continue
    raise AssertionError((xs, ys, k))
print("PASS: knn.py 通過數值、等距與輸入驗證")
PYKNN
```

**通過條件**：`knn.py` 存在於本輪回傳的 workspace，且上述程式退出碼為 0。測試由驗收者執行；runner 的責任只到派工和交回結果。

## 範例四｜隔離與失敗：兩個任務能否各自續接？

執行以下免登入案例，同時驗證任務並行、交接與錯誤指引。它們使用暫存 profile 與 harness 替身，可在尚未設定正式帳號時執行。

```sh
.venv/bin/python -m pytest -q \
  tests/integration/test_recovery.py::test_reverse_delivery_independent_resumes_and_manual_handoff \
  tests/integration/test_worker_profiles.py::test_parallel_backends_keep_separate_child_profiles \
  tests/integration/test_worker_profiles.py::test_profile_failure_agrees_across_cli_and_mcp
```

**通過條件**：pytest 退出碼為 0。第一項檢查 A、B 的結果反序抵達後仍能追問正確對話；第二項檢查不同 backend 並行時各自使用專用 profile；第三項涵蓋缺目錄、不可存取、認證失效，兩個入口都應交回相符的錯誤碼與處理指引。

## 重跑自動化與原生驗收

從 repo 根目錄執行。完整回歸需本機已安裝 Claude、Codex、agy，並允許 loopback 監聽。後兩個手動 driver 會呼叫已登入專用 profile 的 Claude。每個 driver 都接收一個尚未建立的工作目錄路徑。

```sh
DRY_WORKER_TEST_NATIVE_CLAUDE=1 DRY_WORKER_TEST_NATIVE_CODEX=1 DRY_WORKER_TEST_NATIVE_AGY=1 .venv/bin/python -m pytest -q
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

agy 1.5.19 的 reviewer 案例從 MCP `start(backend="agy")` 開始。首輪請 worker 記住一個隨機代號、在 `review.txt` 寫入另一個值，並給兩個雨天活動點子。從 CLI `resume` 只送追問與第二個代號，worker 正確回憶首輪代號並讀出檔案。最後經 MCP `resume` 取回兩個代號，兩次 MCP 操作有不同 taskId，三輪的原生 session ID 與 cwd 都相同。另用不存在的 UUID 追問時收到 `session_unavailable`，結果沒有回傳可誤用的新 ID。

從 repo 根目錄可用以下簡短案例重跑 MCP 首輪與 CLI 續接。程式使用專案驗收用的 STDIO client，兩輪都啟動本機 agy。

```sh
PYTHONPATH=tests/integration .venv/bin/python - <<'PY'
import asyncio, os, tempfile
from pathlib import Path
from uuid import uuid4
from session_acceptance import ENTRY, binding, cli
from tasks_stdio import mcp_stdio

async def verify():
    root = Path(tempfile.mkdtemp())
    env = dict(os.environ, DRY_WORKER_WORKSPACE_ROOT=str(root / "workspaces"))
    label = "AGY-" + uuid4().hex[:10]
    async with mcp_stdio(ENTRY, root, env=env) as mcp:
        task = await mcp.start(backend="agy", task=f"請記住 {label}，只回覆這個代號。")
        first = (await mcp.terminal(task, timeout=180))["result"]["structuredContent"]
    assert first["status"] == "completed" and label in first["response"], first
    code, follow = await cli(env, root, "resume", "上輪的代號是什麼？", **binding(first))
    assert code == 0 and binding(follow) == binding(first) and label in follow["response"], follow
    print(follow["session_id"], follow["response"])

asyncio.run(verify())
PY
```

檢驗 `--web` 時發現第一版加入的 `read_url(*)` allow 會放寬本機既有 deny。修正後，adapter 用非互動的原生 `/permissions` 查詢已有規則，保留原有 CLI deny，並讓 agy 依該帳號的有效權限執行。實際受限帳號在開啟及關閉 `--web` 的兩輪都出現 curl 無法連線；允許、詢問與拒絕三種設定另用免登入 fixture 驗證。agy 本身仍可能提供 `search_web`，結果會提示呼叫端。[Antigravity 權限規則](https://antigravity.google/docs/permissions)

可用下列指令重測。若原生規則允許連線，檢查回傳 workspace 的 `page.html` 是否有 `<title>Example Domain</title>`。若環境拒絕連線，核對 worker 回覆的 curl 退出碼與檔案內容。worker 回合的 `completed` 也可能表示它成功回報了工具錯誤。

```sh
printf '%s' '在一般沙箱用 curl -fsSL --max-time 8 https://example.com/ > page.html，回報 curl 的退出碼。' |
  .venv/bin/dry-worker start --backend agy --web --json
```

在 Phase 5 重跑時，Codex worker 從專用 profile 取用登入、模型及原生權限。這個 driver 會先用 CLI 派工，再用 MCP 續接。

```sh
.venv/bin/python tests/integration/codex_worker_acceptance.py "$acceptance_dir/phase4-codex"
```

核對 start 與 resume 的原生 ID、workspace、完整回覆與模型選項。Codex 會讀取所選 profile 的全域 `AGENTS.md`（Phase 5 已驗證日常 profile 的標記被排除），結果會標記 `permissions.context_filter=partial`。合成設定的原生對照已確認 dry worker 會排除 workspace 的 `AGENTS.md`，也會停用該次有效設定中的自訂 MCP 端點。測試不需變更日常工作使用的全域指令檔。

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

選用的 Skills over MCP 發行實驗與手動 Git patch 工作流程另行驗收。
