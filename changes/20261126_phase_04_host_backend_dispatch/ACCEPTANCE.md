# Phase 4 驗收紀錄

基準為 Phase 3 commit `6ac8016`，實作位於 `feature/phase-04-host-backend-dispatch`。本次環境為 macOS、Claude Code 2.1.332、Codex 0.172.0。agy 最初為 1.5.17，最後 repo cwd 試驗的 discovery 為 1.5.18。

## 本次實測

| 路徑 | 結果 |
| --- | --- |
| 已登入 Codex worker，CLI start → 現代 MCP client 的標準 Tasks resume | 兩輪 completed、exit 0，均回傳 `CODEX-1fdbfc4a`，同一原生 thread 與非 Git workspace。首輪 web disabled、effort low，次輪 web live、effort backend_default。MCP 從標準 handle 取得結果。 |
| 已登入 Codex worker 的錯誤診斷 | 未知 UUID 在 CLI 與 MCP 均為 `session_unavailable`，原生 stderr 為 `no rollout found for thread id`，指引查 native codex profile。原生拒絕無效 effort，runner 回 `unsupported_effort`。 |
| Claude host → Codex worker | 原生本機 plugin 安裝另在暫存 profile 驗證。正式登入的 fresh session 以原生 `--plugin-dir` 載入本次 bundle，呼叫已命名的 skill，實際執行 CLI discovery、兩輪背景 CLI，讀取退出碼與結果。兩輪均回 `HOST-5afff0cb`，同一 session／workspace。 |
| Codex host → Claude worker | 原生暫存 profile 完成安裝，`debug prompt-input` 顯示 plugin catalog。正式登入的 fresh session 以本輪 marketplace 參數運行，shell 實際讀取暫存 profile 的已安裝 skill，再做 CLI discovery、start、resume。兩輪均回 `HOST-8780fbb5`，同一 session／workspace。正式登入的這條路徑證明主代理讀取了已安裝檔案並派工，未證實同一 profile 自動載入 catalog。 |
| Claude host → agy worker | Reviewer 獨立實測兩筆原生 CLI 工具結果，兩輪均完成、同一 binding，回覆代號 `HOST-3de202ad`。 |
| Codex host 的 MCP | 原生 Codex app-server 工具呼叫收到 `-32021`，驗收 driver 所用替代 CLI 的 worker 是 fixture。標準 MCP client 呼叫真實 Codex worker 的證據見首列。 |
| Claude host 的 MCP | 原生單次 `claude -p` 的 `server/discover` 有宣告 Tasks，實際 `start` 仍在啟動前以缺少該請求的 Tasks capability 遭拒，無 handle。Reviewer 在同版本以長開的 stream-json stdin 與 `CLAUDE_AUTO_BACKGROUND_TASKS=1` 實測收到 `task_started`、`task_notification` completed 和主對話結果，並獨立確認一次性 `-p` 收到 `-32021`。 |
| agy host → Claude 或 Codex worker | 原生 install、skill read 與 CLI discovery 成功。暫存 cwd 的 host shell 執行 repo 內 CLI 時曾回 127；使用 repo cwd 和 CLI 絕對路徑後，`backends` 成功，Claude 仍為 `cli_missing`。指定 Codex 時可找到 0.172.0，start 回 `configuration_invalid`，原生有效 MCP 設定列舉失敗，無 worker 或 session，無法 resume。Reviewer 以 agy 原生沙箱查到 `codex mcp list` bootstrap 讀 `~/.codex/config.toml` 為 `Operation not permitted`；在同一沙箱補 `~/.local/bin` 仍看不到 Claude。agy 的正常登入可用。 |
| agy host → agy worker | Reviewer 原生 1.5.19 讀取 skill、discovery 顯示 agy available，start 已進程序。巢狀 agy 的原生沙箱拒絕讀取 `~/.gemini/antigravity-cli/installation_id`，`Operation not permitted`，未送模型、無 session。Host 仍 blocked。 |
| agy host 的 workspace-scoped MCP | Reviewer 實測 `.agents/mcp_config.json` 到達 `server/discover`，正式工具呼叫遭既有 MCP deny 拒絕，無 worker 啟動。維持原政策，等待使用者決定是否給本次單獨授權。 |

Reviewer 也獨立完成真實 Codex CLI → MCP → CLI 三輪，沿用 cwd、讀寫同一檔案並保留兩個隨機代號。另外用 web=true 取得 PEP 20 的原生 `web_search` item 及正常回答。

## agy worker

- **原生 wire，agy 1.5.18。** 已登入的 CLI 在非 Git cwd 讀取一條 UTF-8 NDJSON user event，stdin EOF 後在 stdout 交回原生 `result`。使用 `--conversation` 的下一個行程記得首輪代號。原生純文字 stdin 搭配空 `-p` 曾回 empty prompt，因此 adapter 使用 stream-json，省略 `-p`。原生未知 ID 可回警告後另開對話，adapter 先確認 `init.conversation_id` 才送出追問。
- **公開 CLI 實測。** 已登入的 agy 1.5.19 在共用 runner 回傳完整 `AGY_ADAPTER_0359\n第二行 🌱\n`，以同 ID／cwd 續接取回代號；加入原生 permissions 查詢後再次通過。最終複驗 session `f191a6c5-f983-461e-9fc9-0db7e0352b14`，workspace 根為 `/tmp/drydock-agy-integrated.9notf4oc/workspaces`。首輪原生 exit 0，指定 `gemini-4-carbon-low`、effort `low`。次輪 exit 0，省略 model 與 effort。以正確 workspace 提供未知 ID 時 CLI exit 1，回 `session_unavailable`、無 session／回答。原生 `--model gemini-4-carbon-low --effort medium` 的不相容組合與未知模型、非法 effort 均實測遭拒。MCP 標準 Tasks 走同一個 runner，repository fixture 已證明 CLI→MCP，真實跨入口由 reviewer 獨立驗證。
- **原生政策查詢。** 在既有登入下用 `agy -p /permissions --output-format json --settings '{"disableSlashCommands":false}'` 取得本機原生結構化 `command.data.permissions`。以單輪 deny 加入合成 marker，原生回報的 global deny 被取代，已有 URL deny 消失。Adapter 因此只取 global deny，合併本輪限制後以 0600 暫存檔交給原生 CLI。原有 allow、ask 與其他 scope 仍由原生處理。查詢輸出不回報或寫入 runner 紀錄。
- **網路。** 第一版的 session wildcard allow 使既有 URL deny 的帳號仍能 `curl` 到 HTML，此為修正前的缺陷證據。移除 grant 並保留原生 deny 後，1.5.19 正常 sandbox 的 CLI `--web` 與同 ID 省略 `--web` 兩輪均保留限制，curl 回 `(6) Could not resolve host`，無 HTML。記錄在 `/tmp/drydock-agy-web.tkna2h28`。合成免登入 fixtures 驗證 native 已允許時使用原生授權，以及 ask／deny 維持、下一輪 dry 恢復 URL deny。沒有用移除真實帳號 deny 的方式測正向分支。
- **Dry 邊界。** 1.5.18 的原生 `init` 仍列出 `search_web`、瀏覽器、子代理與通用 MCP 工具。實試在 `read_url(*)` deny 下 `search_web` 仍有公開 PEP 20 搜尋結果。web=false 的公開結果有 warning。原生 session 設定無可靠開關可同時排除額外工具、rules、hooks、skill catalog、plugins 或 MCP discovery／注入；`mcp(*)` 是呼叫限制。保留原生 sandbox 和 profile，回報 `context_filter=partial`。
- **Fixture。** 驗證超過 64 KiB 的 init、init 後同流輸出、錯 ID 零輸入、SIGKILL 時保留合法 init ID／部分回答、Tasks 取消與 deadline 回收、原生結構化工具權限警告，以及 host profile 啟動錯誤去除 Go stack。政策 fixture 不啟動 agy 或登入。

以已登入的正常 profile 從 repo 根目錄重跑 CLI 兩輪。合成政策測試直接執行 pytest。

```sh
work="$(mktemp -d /tmp/drydock-agy.XXXXXXXX)"
export DRY_WORKER_WORKSPACE_ROOT="$work/workspaces"
export DRY_WORKER_CONFIG="$work/runner.toml"
touch "$DRY_WORKER_CONFIG"
printf '%s' 'Remember AGY_DEMO_2918. Reply with the code on line one and 第二行 🌱 on line two.' |
  dry-worker start --backend agy --model gemini-4-carbon-low --effort low --json > "$work/start.json"
sid="$(jq -r .session_id "$work/start.json")"
workspace="$(jq -r .workspace "$work/start.json")"
printf '%s' 'What was the code? Answer with only the code.' |
  dry-worker resume --backend agy --session-id "$sid" --workspace "$workspace" --web --json
python -m pytest -q tests/unit/test_agy.py tests/integration/test_agy_worker.py
```

本次 agy 變更後，免登入全套為 **85 passed、6 skipped**，agy 與 host driver 針對性測試為 **18 passed**。Ruff、ty 0.0.78、測試命名 hook 與 `git diff --check` 通過。未在暫存 HOME 登入，也未將暫存 HOME 的原生啟動列為驗收。

## Dry、串流與程序邊界

- 以真實 Codex 的暫存合成設定、`debug prompt-input`、app-server 原生設定與 hook 查詢作對照。確認專案 AGENTS.md 與派工 skill 不進 dry startup prompt，原生設定辨識的 MCP endpoints（含分層、點號名稱及 HTTP proxy）與本機 hook 停用。合成 profile 的模型、medium effort、read-only sandbox 與 on-request approval 保留。Codex 0.172.0 的全域 AGENTS.md 仍會注入，回報 `permissions.context_filter=partial` 和 `global_agents_instructions`。本次維持既有 profile、原生登入和 sandbox。
- 同一版本使用 loopback Responses fixture，首段串流在 `response.completed` 前關閉，原生 Codex 重連一次。共兩個 HTTP requests，最終 `turn.completed`、exit 0，保留完整 `RECOVERY_OK`，重連錯誤為可見 warning。`turn.failed` 或非零退出仍失敗。此 HTTP fixture 無公網或真實登入。
- 真實 Codex 在 loopback 串流尚未結束時取消共用 Runner，fixture 觀察到原生客戶端關閉連線，且全程只有一次 request。另經公開 `dry-worker start --json` 驗證 worker crash。模型 fixture 先要求實際 `exec_command`，在第二個模型請求在途時，測試用該連線與 CLI 子程序群組辨識原生 Codex，只對該 PID 送 SIGKILL。公開 CLI exit 1、`status=failed`，結果保留 SIGKILL 的退出事實（signal 9 或原生 launcher 的 137）、`worker_failed` 與先檢查 workspace 的指引。既有產物 `produced.txt` 保留，總計兩次正常步驟的 POST，沒有重送。
- 上述原生 `exec_command` 使用合成 `workspace-write` profile，成功寫 workspace，外部測試檔收到原生拒絕而保持原樣。沙箱內同一工具的 TCP 連線遭拒，測試程序對同一 loopback endpoint 的對照組成功。首輪以 web disabled 送出，原生模型請求未有 web search 工具。正式 profile 與 sandbox 未改動。Claude 真實原生工具／web 實測及權限邊界沿用 [Phase 1 驗收](../20261126_phase_01_isolated_response/ACCEPTANCE.md)。共用 CLI／MCP 另有逾時、取消、程序群組和 EOF 測試。Skills over MCP 為選用，本次未驗收。

## 重跑測試與驗收

從 repo 根目錄，在現有環境中選用上述版本，確認三個 native executables 可由 PATH 找到。worker 與 host 各自使用原生登入。

```sh
repo="$PWD"
export PATH="$repo/.venv/bin:$PATH"
DRY_WORKER_TEST_NATIVE_CODEX=1 DRY_WORKER_TEST_NATIVE_CLAUDE=1 python -m pytest -q
DRY_WORKER_TEST_NATIVE_CODEX=1 python -m pytest -q tests/integration/test_codex_native_stream.py
DRY_WORKER_TEST_NATIVE_CODEX=1 python -m pytest --count=3 -q \
  tests/integration/test_codex_native_stream.py -k 'cancel or worker-killed'
ruff check src tests plugins
ruff format --check src tests plugins
ty check src tests plugins
git diff --check

work="$(mktemp -d /tmp/drydock-phase4.XXXXXXXX)"
python tests/integration/codex_worker_acceptance.py "$work/codex-worker"
python tests/integration/codex_acceptance.py "$work/codex-mcp" --mode codex
python plugins/package.py "$work/bundle" --cli-only
python tests/integration/host_plugin_acceptance.py claude "$(command -v claude)" \
  "$work/bundle" "$work/claude-host" --backend codex

mkdir "$work/codex-profile"
CODEX_HOME="$work/codex-profile" codex plugin marketplace add "$work/bundle"
CODEX_HOME="$work/codex-profile" codex plugin add drydock-agents@drydock-local
python tests/integration/host_plugin_acceptance.py codex "$(command -v codex)" \
  "$work/bundle" "$work/codex-host" --backend claude \
  --installed-skill "$work/codex-profile/plugins/cache/drydock-local/drydock-agents/0.1.0/skills/dry-worker/SKILL.md"
```

Codex host 的暫存 profile 用於驗證安裝，`--installed-skill` 讓已登入的 host 用工具讀取該原生安裝的檔案。host 原始命令會存入個案的 `invocation.json`。Claude 長開 stdin 的證據屬 reviewer 原生實測，純 CLI driver 不測 MCP。

agy 可用下列一次性安裝重跑。沿用 repo cwd，runner workspace 與驗收 trace 仍在獨立暫存位置。安裝前查同名項目，結束時只卸載本次唯一名稱。下面指定 `--backend agy` 重現巢狀 agy 啟動。既有沙箱仍可能拒絕 profile 存取。改成 `--backend codex` 可重跑先前的 host→Codex 路徑。

```sh
python - "$work" <<'PY'
import json
import shutil
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

work = Path(sys.argv[1]).resolve()
repo = Path.cwd()
agy = shutil.which("agy")
assert agy is not None
bundle = work / "agy-bundle"
subprocess.run([sys.executable, "plugins/package.py", str(bundle), "--cli-only"], check=True)
root = bundle / "plugins/agy"
manifest = root / "plugin.json"
name = f"drydock-phase4-{uuid4().hex[:12]}"
manifest.write_text(json.dumps(json.loads(manifest.read_text()) | {"name": name}))

def present():
    listing = subprocess.check_output([agy, "plugin", "list", "--json"])
    return any(item["name"] == name for item in json.loads(listing))

assert not present()
try:
    subprocess.run([agy, "plugin", "install", str(root)], check=True)
    assert present()
    result = subprocess.run([
        sys.executable, "tests/integration/host_plugin_acceptance.py",
        "agy", agy, str(bundle), str(work / "agy-host"),
        "--plugin-name", name, "--backend", "agy", "--cwd", str(repo),
        "--dry-worker", str(repo / ".venv/bin/dry-worker"),
    ])
finally:
    if present():
        subprocess.run([agy, "plugin", "uninstall", name], check=True)
        assert not present()
raise SystemExit(result.returncode)
PY
```

driver 驗證原生工具紀錄中的實際 skill read、discovery 與兩次成功派工，檢查兩輪使用指定 backend、同一 session／workspace、續接 prompt 沒有重送代號且回覆有代號。只有 host exit 0、等待文字或權限請求時，driver exit 2。可對個案目錄用同一命令加 `--verify` 離線核對。本輪本機 traces 位於 `/tmp/drydock-phase4.pSrZxHEN/{live-claude,live-codex,live-agy-repo,live-agy-codex,claude-mcp-only,codex-mcp-probe}`。這些是一次性測試產物。

加入 worker SIGKILL 案例後，雙原生旗標全套為 **73 passed**。後續修正 loopback fixture 將 TCP reset 與 EOF 同樣視為連線中斷，`cancel` 與 `worker-killed` 各連跑三次，共 **6 passed**。Ruff、ty 0.0.78 與 `git diff --check` 通過。歷史測試及前期 hold／resume 紀錄保留在各 phase。
