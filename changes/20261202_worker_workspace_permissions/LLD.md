# LLD：逐次派工設定 worker 工作目錄權限

## 1. 現有接線與設計邊界

CLI 的 `_run_round` 先解析 stdin 為 `WorkerRequest`，再和執行選項組成 `StartRequest` 或 `ResumeRequest`。MCP 從同一組模型發布工具輸入 schema，並在收到 Tasks 請求後交給同一個 Runner。[CLI 入口](../../src/drydock_agents/interfaces/cli.py#L315) · [MCP 入口](../../src/drydock_agents/interfaces/mcp_server.py#L291)

Runner 建立或取回私有 workspace，再把它交給 adapter 當 `Command.cwd`。CLI 和 MCP 的續接都以 `backend`、`session_id`、`workspace` 形成既有 binding。這個 feature 把外部 worktree 當成每輪額外授權的目錄，私有目錄繼續用於啟動與續接。本輪設定透過原生 argv 或原生 CLI 接受的一次性 settings 交付。`init` 繼續負責 profile 與登入。[Runner](../../src/drydock_agents/core/runner.py#L134) · [Workspace](../../src/drydock_agents/core/workspace.py) · [Profile 初始化](../../src/drydock_agents/core/initialization.py)

## 2. 共用請求契約

在 `core/schemas.py` 的 `StartRequest` 新增選填的 `workspace_access: WorkspaceAccess | None = None`。`ResumeRequest` 從 `StartRequest` 繼承這個欄位。`WorkspaceAccess` 採用與既有 request 一致的嚴格 Pydantic 驗證。[現有 request 模型](../../src/drydock_agents/core/schemas.py#L42)

| 欄位 | 格式 | 語意 |
| --- | --- | --- |
| `worktree` | 必填絕對目錄路徑 | 呼叫端授權 worker 使用的 checkout。呼叫端負責準備並管理該目錄。 |
| `temp_dir` | 選填絕對目錄路徑 | 呼叫端為本輪準備的可寫暫存目錄。指定時作為 worker shell 的 `TMPDIR`。 |
| `runtime_dirs` | 絕對目錄路徑陣列，預設空 | 直譯器或測試程式依賴的外部目錄。此欄位要求讀取和執行所需的存取。 |
| `test_argv` | 選填字串陣列，至少一項 | 呼叫端指定的單一測試 invocation，供需要逐指令允許的 adapter 使用。首項為非空的執行檔，其餘為參數。是否要求執行由任務文字決定。 |

CLI 的 `start` 和 `resume` 新增 `--worktree`、`--temp-dir`、可重複的 `--runtime-dir` 及 `--test-argv-json`。四個選項由同一處組成巢狀物件。純文字和 `--input-format json` 的 stdin 繼續承載現有 `WorkerRequest`。MCP 直接呼叫 Core schema 所公布的 `workspace_access` 物件。

```json
{
  "backend": "claude",
  "task": "請在指定 worktree 修改 parser 並執行指定測試。",
  "requirements": [
    "從 /repo/.worktrees/parser 執行 /repo/.worktrees/parser/.venv/bin/python -m pytest -q --basetemp /private/tmp/drydock-parser-check/pytest。"
  ],
  "workspace_access": {
    "worktree": "/repo/.worktrees/parser",
    "temp_dir": "/private/tmp/drydock-parser-check",
    "runtime_dirs": ["/opt/python/3.12"],
    "test_argv": [
      "/repo/.worktrees/parser/.venv/bin/python", "-m", "pytest", "-q",
      "--basetemp", "/private/tmp/drydock-parser-check/pytest"
    ]
  }
}
```

`WorkerRequest.message()` 繼續序列化 `task`、`context` 和 `requirements`。呼叫端在文字中告訴 worker 工作位置與要做的事，結構化欄位才用於產生原生授權。續接時呼叫端重新提供本輪的外部路徑和測試指令。省略整個物件時套用該 backend 的既有基準政策。

## 3. Runner、工作目錄與程序

1. Pydantic 驗證絕對路徑、字串型別與 NUL。Runner 在準備階段把每個明確提交的目錄用 `Path.resolve(strict=True)` 解析成實際目錄，依解析結果保序去重。型別、格式或目錄驗證失敗以 `invalid_input` 回傳欄位路徑。缺少目錄時由呼叫端準備。預先驗證可判斷路徑是否存在，實際可寫或可執行由原生 sandbox 和 host 決定。
2. `Runner._perform` 接收本輪 request，在建立或續用既有私有 workspace 後，把已解析的 `WorkspaceAccess` 傳給 `Adapter.prepare_command(..., workspace_access=...)`。Adapter 決定原生參數與規則。原生版本或規則語法無法表達所請求的範圍時，在送出模型任務前回 `workspace_access_unsupported`，帶 backend、欄位與已知限制。
3. 各 adapter 維持私有 `Command.cwd` 和原生 session binding。實際專案操作明確使用 worktree。shell 工具支援工作目錄欄位時直接指向該目錄，否則由 worker 先切換到確切的 worktree 再執行。agy 加入目錄後曾選用額外目錄當 shell 起始位置，驗收要檢查實際測試 cwd。
4. 以 `Command.env_overrides` 逐輪注入 `TMPDIR`，與 `profile_command` 的環境設定合併。可寫權限仍由本輪 native CLI 參數提供。測試工具若有專用暫存選項，由呼叫端在 `test_argv` 指定並放在授權範圍內。實測若 harness 清除 `TMPDIR`，adapter 使用該 harness 的本輪 shell 環境參數，並驗證實際工具內的值。
5. 保留 `execution.py` 的 argv 陣列、stdin、程序群組及一次性 settings 檔生命週期。驗證與命令建構不改動程序全域環境。Runner 只清理由自身建立的一次性設定，呼叫端負責外部 worktree、暫存目錄及測試產物。[程序啟動](../../src/drydock_agents/core/execution.py#L101) · [Profile 環境合併](../../src/drydock_agents/core/profiles.py#L118)

## 4. 原生 adapter 對應

### Codex

Codex 0.172.0 以 `-c default_permissions=<名稱>` 和一次性的 `permissions.<名稱>` 設定執行 scoped round。該原生 profile 擴充 `:workspace`，使用本輪 worktree、暫存目錄和已生效的基準 roots。暫存排除規則使用 TOML inline table，`shell_environment_policy.set.TMPDIR` 傳入指定的暫存目錄。runtime 使用原生 sandbox 的讀取權限。既有 dry 設定、MCP 查詢與 output schema 沿用原先流程。[Codex adapter](../../src/drydock_agents/adapters/codex/adapter.py#L146) · [原生 permissions profiles](https://learn.chatgpt.com/docs/permissions)

基準取自 app-server 的 ephemeral `thread/start`，因此空 profile 也能依當前 cwd 取得原生衍生的有效 sandbox。Scoped round 的 profile 定義只在該次 argv 存在。續接帶新 scope 時重新傳送定義。省略 scope 時以 `thread/resume` 做無模型回合的準備檢查，只有原生回報缺少該次授權專屬的 profile ID 才還原基準。原生具名基準使用原生 ID，legacy 基準使用 `--sandbox <mode>` 和明確的 `sandbox_workspace_write.writable_roots`。兩種接線都保有既有 session 和私有 cwd。普通續接沿用既有 exec 參數及診斷。省略輪由原生 profile 載入失敗阻止舊授權繼續生效；Drydock 不建立本地 marker 或鎖。[實作](../../src/drydock_agents/adapters/codex/workspace_access.py) · [原生對照結果](ACCEPTANCE.md)

### Claude Code

`--add-dir` 加入 worktree，按需加入可寫暫存目錄。在既有 `--allowedTools` 保留私有 workspace 的 `Edit(/**)`，並追加以雙斜線錨定的 worktree 規則 `Edit(//absolute/path/**)`。runtime 依原生 Bash sandbox 的有效讀取政策。保留 safe mode、原生 deny 與管理規則。[Claude adapter](../../src/drydock_agents/adapters/claude/workspace_access.py) · [Claude Code file tool permissions](https://code.claude.com/docs/en/permissions) · [Bash sandbox](https://code.claude.com/docs/en/sandboxing)

提供 `test_argv` 時，用 POSIX shell quoting 產生單一測試子命令，加入對應的 `Bash(<exact-command>)`。切換 cwd 和測試指令各自接受原生檢查。實測若需要額外允許 `cd`，只加入 `Bash(cd <確切 worktree>)`。若路徑或參數會被原生 permission parser 解讀為無法限定的 glob，傳回帶欄位的 `workspace_access_unsupported`。驗收同時檢查成功寫檔、指定命令可執行與不同命令仍依原生核准流程處理。[Claude Code compound commands](https://code.claude.com/docs/en/permissions#compound-commands)

### agy

Scoped round 啟用 `--sandbox`。agy 透過既有的一次性 `--settings <file>` 傳入 worktree／暫存目錄的精確 `write_file(...)`，以及 runtime 的精確 `read_file(...)`。曾用 `--add-dir` 加入的 worktree 在續接後仍可寫入，因此採用一次性 mount 規則表達本輪授權。前置 `/permissions` 查詢保留 CLI global deny，並在注入本輪目錄規則時讀取與合併 CLI global allow。續接的原生 ID 確認仍先於 prompt。[agy adapter](../../src/drydock_agents/adapters/agy/workspace_access.py#L103) · [Antigravity CLI permissions integration](https://antigravity.google/docs/sandbox?tab=cli#cli-permissions-integration)

agy 1.5.21 的 shell sandbox 拒絕 `read_file(<目錄>/**)`，精確目錄規則可讓 worktree 外的 uv Python 啟動、載入 library 並從正確 cwd 跑完測試。寫入 runtime 的探針由原生 sandbox 拒絕。測試指令依原生 command 核准機制執行。[原生對照結果](ACCEPTANCE.md)

## 5. 結果與診斷

- `TaskResult.workspace` 延續原有 binding。`permissions.workspace_access` 在有本輪授權時回傳規範化的 `worktree`、`temp_dir`、`runtime_dirs` 及布林值 `test_argv_requested`。這組資料描述送入原生 CLI 的請求。有效權限以實際原生工具結果為準。
- 沿用 `Diagnostic` 的 `field`、`layer`、`detail` 及現有 `tool_permission_denied`。依已知原生事件辨認寫入、暫存或測試執行的拒絕，保留可取得的路徑及拒絕原因，依現有規則遮蔽憑證。缺少證據時報告原生拒絕的操作及已知資訊。
- `TaskResult.status` 及 `exit_code` 仍描述 harness 回合。呼叫端根據實際測試指令、cwd 和測試退出碼判定測試結果。只有回答文字或 harness 正常退出時，測試標為未驗證。原生驗收可以從 harness 工具事件或獨立測試探針取得證據。[TaskResult](../../src/drydock_agents/core/schemas.py#L131) · [Runner 終態](../../src/drydock_agents/core/runner.py#L172)

## 6. 驗收矩陣

| 案例 | 預期證據 |
| --- | --- |
| CLI 和 MCP | 相同請求產生等價 native argv 和 session settings。整理無效欄位、相對路徑、缺目錄及 scalar 誤用陣列等案例。無效輸入零次派工。 |
| 兩個 repo 與續接 | 首輪用 A，續接用 B，再續接省略權限。在受控 profile 的原生 sandbox 中確認各輪可寫路徑與生效 policy，並核對 session UUID、私有 workspace、profile 內容與未授權目錄的探針結果。 |
| 三家原生寫檔及測試 | 分別記錄原生 file tool、shell 實際 cwd、`TMPDIR`、指令、測試退出碼及可驗證的產物。agy 增加外部 uv runtime 正反向對照。 |
| 權限阻礙 | 原生或 host 拒絕授權時，CLI 與 MCP 回報被拒路徑或工具、原生原因及已知執行事實。 |
| 既有入口 | 原有純文字與 JSON stdin、無外部目錄的普通 start/resume、Tasks capability 拒絕、取消清理、原生輸出 schema 及 profile 設定走回現有路徑。 |
