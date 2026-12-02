# Workspace access 驗收紀錄

驗證環境為 macOS 26.6.2，Python 3.14.8，pytest 9.2.0，Pydantic 2.14.4，FastMCP 4.2.6。原生 CLI 版本為 Codex 0.172.0、Claude Code 2.1.334、agy 1.5.21 和 1.5.22。預設 PATH 另找到 Codex 0.147.0。Codex 和 Claude 使用真實 CLI 及本機模型 stub。agy 同時使用本機 stub 和已登入的專用 profile。

## 重跑指令

```sh
.venv/bin/python -m pytest -q tests/unit tests/integration --ignore-glob='*native*.py' --ignore=tests/integration/test_claude_scoped_rule.py

.venv/bin/python -m pytest -q tests/unit tests/integration/test_{cli,mcp,resume,agy_worker,worker_profiles}.py

.venv/bin/python -m pytest -q --tb=short tests/unit/test_{agy,claude,codex,runner,worker_contract}.py tests/integration/test_{agy_worker,mcp}.py
.venv/bin/python -m pytest -q --tb=short tests/unit/test_runner.py tests/unit/test_agy.py

# PATH 的 codex 須解析到 0.172.0。
DRY_WORKER_TEST_NATIVE_CODEX=1 DRY_WORKER_TEST_NATIVE_CLAUDE=1 \
  .venv/bin/python -m pytest -q --tb=short --assert=plain \
  tests/integration/test_codex_workspace_access_native.py \
  tests/integration/test_codex_native_dry.py \
  tests/integration/test_codex_native_stream.py \
  tests/integration/test_claude_scoped_rule.py

# 傳入已安裝的 uv Python 目錄。測試會先複製到 probe 目錄。
DRY_WORKER_TEST_NATIVE_AGY=1 \
  DRY_WORKER_TEST_AGY_RUNTIME="$HOME/.local/share/uv/python/cpython-3.12.12-macos-aarch64-none" \
  .venv/bin/python -m pytest -q --tb=short --assert=plain \
  tests/integration/test_agy_workspace_access_native.py

# 單獨重跑，以 repo 內的 loopback 測試驗證 profile JSON 結構。
DRY_WORKER_TEST_NATIVE_AGY=1 .venv/bin/python -m pytest -q --tb=short --assert=plain \
  tests/integration/test_agy_workspace_access_native.py::test_agy_native_workspace_scope_replacement
```

Codex 和 Claude 測試需能綁定 loopback。初次受限執行得到 `bind: Operation not permitted`，Codex 的 `sandbox-exec` 另回 `sandbox_apply: Operation not permitted`。原生驗收使用可啟動本機 stub 和 harness 自身 sandbox 的環境。

## 已驗證的路徑

| 組合 | 測試證據 |
| --- | --- |
| TASK-001 單元與非原生整合 | 219 passed、1 skipped。覆蓋巢狀欄位、路徑規範化、併發、取消／逾時與既有契約。 |
| CLI／MCP | 92 passed 的定向組合包含 argv、欄位診斷、CLI → MCP 與 MCP → CLI 雙向續接。兩個 checkout、重複 runtime 正規化、私有 cwd 和 `TMPDIR` 由 fixture 檢查。 |
| Adapter 與入口定向回歸 | 112 passed。涵蓋 agy 新設定、Claude 拒絕路徑、Codex 原生事件解析、Runner 與公開入口。初跑曾因 macOS 在回收已退出程序群組時返回 `EPERM` 失敗。修正後 Runner 和 agy 單元測試為 35 passed，含該情況的回歸案例。 |
| 公開入口、profile 和續接回歸 | 178 passed。涵蓋 CLI、MCP、resume、agy worker 和專用 profile。 |
| Codex 和 Claude 原生整合 | 10 passed。包含 Codex 的 4 組逐輪範圍、4 項 dry/profile/stream 回歸，以及 Claude 的 2 項原生規則與 scope 對照。 |
| Codex 0.172.0 原生保留控制 | Legacy roots 由 A 換至 B 後，若第三輪省略參數，workspace-write 基準會保留 B 和上一輪暫存。顯式還原原生 sandbox 及 writable roots 可移除舊授權。一次性具名 profile 缺少定義時，原生會在模型回合前拒絕載入該 session 的已儲存 profile。 |
| Codex 0.172.0 原生基準 | 同一 session 的 A → B → 省略與新普通 round 做對照。涵蓋顯式 read-only、顯式 workspace-write、只有 workspace-write 子設定和不含 sandbox 設定的 profile。最後一輪比較原生實效，隱式基準由原生根據當前 cwd 推導。 |
| Claude Code 2.1.334 | Loopback fixture 驗證帶空格的 worktree 及 Bash 命令。相鄰目錄和變動的 Bash 參數被拒絕。續接保留 session，B 生效且省略時 A 無法寫入。單元測試驗證無法精確表達的 meta characters 及 Write／Edit 拒絕路徑。 |
| agy 1.5.21 唯讀 runtime | 原生 Runner 的兩輪 runtime 測試為 1 passed（93.76 秒）。未加 runtime 時，worktree 寫檔成功而執行 symlink 直譯器得到 127 和 `operation not permitted`。使用精確 `read_file(<絕對目錄>)` 後，`cd '<checkout B>' && .venv/bin/python test_scope.py` 從 B 執行，使用指定暫存且退出 0。對 runtime 的 `touch` 退出 1，檔案未建立。 |
| agy 1.5.22 正式接線 | Live A/B runtime 驗收 1 passed，B 成功跑完腳本並拒絕寫入 runtime 及 A。原生 loopback 驗收另跑 1 passed（10.97 秒），涵蓋同一 session 的 A → B → 省略、全域 allow/deny 及拒絕診斷。 |
| agy 既有規則及 settings 檔 | Fixture 驗證 CLI global allow/deny 和 dry deny 合併、Web 選項、原生 ID 確認與一次性檔案清理。原生 loopback 專用 profile 加入非空 allow/deny，核對實際工具效果和執行前後的 JSON 結構。agy 可能自行重排 profile JSON 格式。 |

### 工具事件和測試結果

- Codex 的本機 stub 收到 shell 工具結果。從 A 和 B 執行，各有 `TEST_CWD`、`TMPDIR` 和 `TEST_EXIT=0`。寫入探針的 73 退出碼與 harness 退出 0 分開記錄。0.172.0 的 `exec --json` 在這次測試輸出 thread、turn、error 和 agent message，未提供 `command_execution` item。拒絕以 loopback 收到的原生工具輸出及檔案結果驗證。Parser 對具有該事件的輸出回傳 `tool_permission_denied`。
- Claude 的 `/bin/sh '<run test.sh>'` 從當輪 worktree 執行。腳本在指定 `TMPDIR` 寫出 cwd，工具輸出包含退出標記。驗收環境使用原生 `dontAsk` 觀察無匹配授權的命令。
- agy 的 `read_file(<目錄>/**)` 實測在 shell 啟動前由 sandbox 拒絕，回報 `globs not supported`。精確目錄規則的執行與拒絕以原生 `step_update.tool_info` 和檔案結果交叉驗證。
- agy 的 `--add-dir` 縮小驗收為 1 failed（101.38 秒）。B 輪仍能在 A 建立 `stale-write`，因此採用一次性 settings 的精確 `write_file(...)`。
- Repo 內的 `test_agy_native_workspace_scope_replacement` 使用本機 stub，在同一 conversation 的 shell 探針得到 A 可寫、B 可寫、A/B 均拒。拒絕的各路徑均收到原生 `Operation not permitted`。先前的 live 普通輪比較在全新輪收到空結構化答案，Runner 回 `response_schema_invalid`。Live 驗收聚焦 A/B 的工具結果，省略輪由 loopback 測試驗證。
- agy 在測試期間由 1.5.21 更新為 1.5.22，舊版限定曾拒絕新版本。1.5.22 初次 loopback 的檔案、拒絕及政策效果已通過，profile 原始字串因原生格式化而不同。改比對 JSON 結構後重跑通過。

## 未驗組合

- 以三個真實 backend 各自完成同一套 CLI／MCP 互換仍待重跑。交換驗收使用 STDIO fixture，三家原生權限各以原生探針檢查。
- Codex 其他版本、具名自訂基準及管理政策組合未開放 scope。管理政策環境實測與 Linux、Windows 原生隔離尚未驗。
- agy 帳號管理政策及其他原生版本尚未驗。
