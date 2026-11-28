# Phase 4 驗收紀錄

基準為 Phase 3 commit `6ac8016`，實作位於 `feature/phase-04-host-backend-dispatch`。本次環境為 macOS、Claude Code 2.1.332、Codex 0.172.0。agy 最初為 1.5.17，最後 repo cwd 試驗的 discovery 為 1.5.18。

## 本次實測

| 路徑 | 結果 |
| --- | --- |
| 已登入 Codex worker，CLI start → 現代 MCP client 的標準 Tasks resume | 兩輪 completed、exit 0，均回傳 `CODEX-1fdbfc4a`，同一原生 thread 與非 Git workspace。首輪 web disabled、effort low，次輪 web live、effort backend_default。MCP 從標準 handle 取得結果。 |
| 已登入 Codex worker 的錯誤診斷 | 未知 UUID 在 CLI 與 MCP 均為 `session_unavailable`，原生 stderr 為 `no rollout found for thread id`，指引查 native codex profile。原生拒絕無效 effort，runner 回 `unsupported_effort`。 |
| Claude host → Codex worker | 原生本機 plugin 安裝另在暫存 profile 驗證。正式登入的 fresh session 以原生 `--plugin-dir` 載入本次 bundle，呼叫已命名的 skill，實際執行 CLI discovery、兩輪背景 CLI，讀取退出碼與結果。兩輪均回 `HOST-5afff0cb`，同一 session／workspace。 |
| Codex host → Claude worker | 原生暫存 profile 完成安裝，`debug prompt-input` 顯示 plugin catalog。正式登入的 fresh session 以本輪 marketplace 參數運行，shell 實際讀取暫存 profile 的已安裝 skill，再做 CLI discovery、start、resume。兩輪均回 `HOST-8780fbb5`，同一 session／workspace。正式登入的這條路徑證明主代理讀取了已安裝檔案並派工，未證實同一 profile 自動載入 catalog。 |
| Codex host 的 MCP | 原生 Codex app-server 工具呼叫收到 `-32021`，驗收 driver 所用替代 CLI 的 worker 是 fixture。標準 MCP client 呼叫真實 Codex worker 的證據見首列。 |
| Claude host 的 MCP | 原生單次 `claude -p` 的 `server/discover` 有宣告 Tasks，實際 `start` 仍在啟動前以缺少該請求的 Tasks capability 遭拒，無 handle。Reviewer 在同版本以長開的 stream-json stdin 與 `CLAUDE_AUTO_BACKGROUND_TASKS=1` 實測收到 `task_started`、`task_notification` completed 和主對話結果，並獨立確認一次性 `-p` 收到 `-32021`。 |
| agy host → Claude 或 Codex worker | 原生 install、skill read 與 CLI discovery 成功。暫存 cwd 的 host shell 執行 repo 內 CLI 時曾回 127；使用 repo cwd 和 CLI 絕對路徑後，`backends` 成功，Claude 仍為 `cli_missing`。指定 Codex 時可找到 0.172.0，start 回 `configuration_invalid`，原生有效 MCP 設定列舉失敗，無 worker 或 session，無法 resume。Reviewer 以 agy 原生沙箱查到 `codex mcp list` bootstrap 讀 `~/.codex/config.toml` 為 `Operation not permitted`；在同一沙箱補 `~/.local/bin` 仍看不到 Claude。agy 的正常登入可用。 |
| agy host 的 workspace-scoped MCP | Reviewer 實測 `.agents/mcp_config.json` 到達 `server/discover`，正式工具呼叫遭既有 MCP deny 拒絕，無 worker 啟動。維持原政策，等待使用者決定是否給本次單獨授權。 |

Reviewer 也獨立完成真實 Codex CLI → MCP → CLI 三輪，沿用 cwd、讀寫同一檔案並保留兩個隨機代號。另外用 web=true 取得 PEP 20 的原生 `web_search` item 及正常回答。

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

agy 可用下列一次性安裝重跑。沿用 repo cwd，runner workspace 與驗收 trace 仍在獨立暫存位置。安裝前查同名項目，結束時只卸載本次唯一名稱。既有沙箱若維持，預期仍會看到上述啟動前診斷。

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
        "--plugin-name", name, "--backend", "codex", "--cwd", str(repo),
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
