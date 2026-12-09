# LLD：Codex 指令警告與派工文件

狀態：已實作（2026-12-08）。設計理由見 [SYSTEM_DESIGN.md](SYSTEM_DESIGN.md)。

本文件的程式與測試已在 `main`（`db2797c`）的副本上實際套用並執行：`uvx ruff@0.15.5 format` 不改動任何一行，`ruff check` 與 `ty check`（ty 1.3.0）通過，`tests/unit` 全部通過（347 個）。每一段「原文」也確認過在目標檔案中恰好出現一次。

行號以 `main` 的 `db2797c` 為準。

## 1. 現有程式

`src/drydock_agents/adapters/codex/output.py` 的 `parse_jsonl_result` 逐行讀 stdout。和指令有關的只有一個分支（第 108～120 行）：

```python
                elif item.get("type") == "command_execution" and item.get("exit_code"):
                    detail = str(item.get("aggregated_output", ""))
                    if any(
                        phrase in detail.lower()
                        for phrase in (
                            "operation not permitted",
                            "permission denied",
                            "sandbox denied",
                        )
                    ):
                        warnings.append(
                            tool_denied_warning("codex", "command_execution", detail)
                        )
```

它在 `case "item.completed" | "item.updated":`（第 80 行）之下，所以兩種事件都會進來。

`core/errors.py` 已有 `tool_denied_warning(backend, tool, detail)`（第 367 行）與 `sandbox_failure_warning(backend, tool, detail)`（第 378 行），簽章相同，不修改。

## 2. `src/drydock_agents/adapters/codex/output.py`

共三處修改。除此之外不改這個檔案的任何一行。

### 2.1 匯入與常數

把 `core.errors` 的匯入（第 7～12 行）與下一行改成：

```python
from drydock_agents.core.errors import (
    Diagnostic,
    diagnostic,
    native_error_text,
    sandbox_failure_warning,
    tool_denied_warning,
)
from drydock_agents.core.schemas import TaskResult

# Codex has no marker for a command its sandbox stopped. A failed command whose
# output has one of these phrases is reported as a possible sandbox failure.
_SANDBOX_EVIDENCE = ("operation not permitted", "permission denied", "sandbox denied")
_SANDBOX_LINES = 5
_SANDBOX_LINE_CHARS = 300
# Codex 0.174.0 emits a failed command with no exit code and no output when the
# worker asks to run it outside the sandbox: a headless run rejects the request.
_NOT_STARTED = (
    "Codex did not start this command and reported no exit code or output. "
    "Codex reports a command this way when the worker asks to run it outside "
    "the sandbox and the headless run cannot approve the request."
)
```

新增的只有 `sandbox_failure_warning` 這個匯入，以及 `TaskResult` 匯入之後的四個常數與兩段註解。常數之後空兩行，接原本的 `def _thread_id`。

### 2.2 新增 `_command_warning`

放在 `_message` 之後、`parse_jsonl_result` 之前：

```python
def _command_warning(item: dict) -> Diagnostic | None:
    command = item.get("command")
    heading = (
        command if isinstance(command, str) and command.strip() else "command_execution"
    )
    exit_code = item.get("exit_code")
    output = item.get("aggregated_output")
    if not isinstance(output, str):
        output = ""
    if item.get("status") == "failed" and exit_code is None and not output.strip():
        return tool_denied_warning(
            "codex", "command_execution", f"{heading}\n{_NOT_STARTED}"
        )
    if not isinstance(exit_code, int) or isinstance(exit_code, bool) or not exit_code:
        return None
    evidence = [
        line.strip()[:_SANDBOX_LINE_CHARS]
        for line in output.splitlines()
        if any(word in line.lower() for word in _SANDBOX_EVIDENCE)
    ]
    if not evidence:
        return None
    detail = "\n".join((heading, *list(dict.fromkeys(evidence))[:_SANDBOX_LINES]))
    return sandbox_failure_warning("codex", "command_execution", detail)
```

對應 [SYSTEM_DESIGN 的判斷規則](SYSTEM_DESIGN.md#判斷規則)：

| 程式 | 規則 |
| --- | --- |
| 第一個 `if` | 規則 1：沒有啟動 → `tool_permission_denied` |
| 第二個 `if` | `exit_code` 不是非 0 的整數 → 不回報。`bool` 是 `int` 的子類別，要排除 |
| `evidence` 與第三個 `if` | 規則 2：有含關鍵字的行 → `sandbox_error`；沒有 → 不回報 |

`dict.fromkeys` 用來去除重複並保留順序。截斷（`[:_SANDBOX_LINE_CHARS]`）在去除重複之前，所以前 300 字元相同的兩行算同一行。

### 2.3 改寫指令分支

把 §1 列出的第 108～120 行整段換成：

```python
                elif (
                    event["type"] == "item.completed"
                    and item.get("type") == "command_execution"
                    and (warning := _command_warning(item)) is not None
                    and warning not in warnings
                ):
                    warnings.append(warning)
```

`warning not in warnings` 比較整個 `Diagnostic`（pydantic model 以欄位值比較），內容完全相同的警告只保留第一筆。

## 3. 測試資料

不新增測試資料檔。指令事件的測試用寫在測試裡的事件（mock），形狀依 2026-12-08 以 Codex 0.174.0 實測的結果（[README 的各項依據](README.md#各項依據)）。專案是公開的，擷取的原始輸出不進版控（[定案 7](README.md#定案)）。

### 3.1 `tests/fixtures/native/README.md`

先前 change 的 `evidence/` 資料夾移除後，第一段不再指向它。和 `main` 相比只改第一段。整個檔案是：

```markdown
# 原生登入失敗測試資料

此目錄的 `<backend>/not-logged-in.*` 是從真實 harness 擷取的輸出，原樣保存。以下保留[來源盤點](../../../changes/20261205_per_adapter_error_mapping/INVENTORY.md)的案例、版本、擷取指令與退出碼。

| 案例 | harness 版本 | 指令 | 退出碼 |
| --- | --- | --- | --- |
| `claude/not-logged-in.*` | Claude Code 2.1.337 | `echo "say hi" \| CLAUDE_CONFIG_DIR=<空目錄> HOME=<空目錄> claude -p --output-format json` | 1 |
| `codex/not-logged-in.*` | Codex CLI 0.174.0 | `CODEX_HOME=<空目錄> HOME=<空目錄> codex exec --json --skip-git-repo-check "say hi" < /dev/null` | 1 |
| `agy/not-logged-in.*` | agy 1.5.25 | `echo '{"event":"user","message":{"content":"say hi"}}' \| HOME=<空目錄> agy --input-format stream-json --output-format stream-json` | 1 |

harness 改變措辭時，以相同方式取得新輸出並新增案例；舊版仍受支援時，保留該版本的舊案例。
```

## 4. `tests/unit/test_codex.py`

### 4.1 改寫既有測試

刪除 `test_codex_uses_path_from_native_command_execution_denial`（第 86～101 行），在同一個位置放入以下內容。這是本次唯一允許修改的既有測試；其他既有測試必須不修改即通過。若其他既有測試失敗，停下來回報，不要改測試。

`SLOW` 與 `BIND_FAILURE` 是依實測形狀寫成的事件內容：一個執行後因沙箱失敗的指令，輸出結尾是 `PermissionError`。路徑是佔位用的 `/workspace`。

```python
# The command events below have the shape Codex 0.174.0 emits.
SLOW = "/bin/zsh -lc 'python3 slow.py'"
BIND_FAILURE = (
    "collected item 0\n"
    "collected item 1\n"
    "Traceback (most recent call last):\n"
    '  File "/workspace/slow.py", line 8, in <module>\n'
    '    probe.bind(("127.0.0.1", 0))\n'
    "PermissionError: [Errno 1] Operation not permitted\n"
)


def command(item_id="1", event="item.completed", **fields):
    item = {
        "id": item_id,
        "type": "command_execution",
        "command": "/bin/zsh -lc 'pytest -q'",
        "aggregated_output": "",
        "exit_code": 1,
        "status": "failed",
    }
    return {"type": event, "item": item | fields}


def parse_commands(task, *events):
    return CodexAdapter().parse(
        output(STARTED, *events, message("OK"), COMPLETED), task
    )


def test_codex_reports_sandbox_failure_with_command_and_evidence(task):
    result = parse_commands(
        task,
        command(
            event="item.started", command=SLOW, exit_code=None, status="in_progress"
        ),
        command(command=SLOW, aggregated_output=BIND_FAILURE),
        command(
            "2",
            command="/bin/zsh -lc 'no-such-binary --version'",
            aggregated_output="zsh:1: command not found: no-such-binary\n",
            exit_code=127,
        ),
        command(
            "3",
            command="/bin/zsh -lc ls",
            aggregated_output="Failed to create unified exec process: "
            "No such file or directory (os error 2)",
            exit_code=-1,
        ),
    )
    (warning,) = result.warnings
    assert warning.code == "sandbox_error"
    assert warning.severity == "warning"
    assert warning.detail == (
        f"{SLOW}\nPermissionError: [Errno 1] Operation not permitted"
    )


def test_codex_reports_command_that_was_not_started(task):
    result = parse_commands(
        task,
        command(command=SLOW, aggregated_output=BIND_FAILURE),
        command(
            "2",
            event="item.started",
            command=SLOW,
            exit_code=None,
            status="in_progress",
        ),
        command("2", command=SLOW, exit_code=None),
        command(
            "3",
            command="/bin/zsh -lc 'python3 -c \"print(1)\"'",
            aggregated_output="1\n",
            exit_code=0,
            status="completed",
        ),
    )
    sandbox, denied = result.warnings
    assert sandbox.code == "sandbox_error"
    assert denied.code == "tool_permission_denied"
    heading, reason = (denied.detail or "").splitlines()
    assert heading == SLOW
    assert "did not start this command" in reason


def test_codex_sandbox_warning_keeps_five_distinct_lines(task):
    lines = [
        f"E PermissionError: Operation not permitted: '/tmp/as-{index}'"
        for index in range(8)
    ]
    text = "\n".join(["collected 400 items", lines[0], *lines, "1 failed"])
    result = parse_commands(task, command(aggregated_output=text))
    (warning,) = result.warnings
    assert warning.detail == "\n".join(["/bin/zsh -lc 'pytest -q'", *lines[:5]])


def test_codex_sandbox_warning_limits_line_length(task):
    text = "x" * 400 + " permission denied"
    result = parse_commands(task, command(aggregated_output=text))
    (warning,) = result.warnings
    assert warning.detail == "/bin/zsh -lc 'pytest -q'\n" + "x" * 300


@pytest.mark.parametrize(
    "fields",
    [
        {
            "exit_code": 0,
            "status": "completed",
            "aggregated_output": "permission denied",
        },
        {"exit_code": 127, "aggregated_output": "zsh:1: command not found: tool"},
        {"exit_code": -1, "aggregated_output": "Failed to create unified exec process"},
        {"exit_code": None, "status": "in_progress"},
        {"exit_code": None, "status": "completed"},
        {"exit_code": None, "aggregated_output": "partial output"},
        {"exit_code": True, "aggregated_output": "permission denied"},
    ],
)
def test_codex_ignores_commands_without_a_reportable_failure(task, fields):
    assert parse_commands(task, command(**fields)).warnings == ()


def test_codex_reports_command_warnings_once_and_only_when_completed(task):
    failed = command(aggregated_output="bind: Operation not permitted")
    rejected = command("2", exit_code=None)
    result = parse_commands(
        task,
        command(event="item.started", aggregated_output="permission denied"),
        command(event="item.updated", aggregated_output="permission denied"),
        failed,
        failed,
        rejected,
        rejected,
    )
    assert [warning.code for warning in result.warnings] == [
        "sandbox_error",
        "tool_permission_denied",
    ]


def test_codex_command_warning_without_command_text(task):
    event = command(aggregated_output="touch: /a/probe: Operation not permitted")
    del event["item"]["command"]
    (warning,) = parse_commands(task, event).warnings
    assert warning.detail == (
        "command_execution\ntouch: /a/probe: Operation not permitted"
    )
```

`Diagnostic.detail` 的型別是 `str | None`。測試因此比對整個字串，或先寫 `detail or ""` 再呼叫字串的方法；直接寫 `warning.detail.splitlines()` 過不了 pre-commit 的型別檢查。

測試與[對外行為變更](README.md#對外行為變更)的對應：

| 行為變更 | 測試 |
| --- | --- |
| #1 | `…reports_sandbox_failure_with_command_and_evidence`、`…keeps_five_distinct_lines`、`…limits_line_length`、`…without_command_text` |
| #2 | `…reports_command_warnings_once_and_only_when_completed` |
| #3 | `…reports_command_that_was_not_started` |
| #4 | `…reports_command_warnings_once_and_only_when_completed` |
| 不回報的情況 | `…ignores_commands_without_a_reportable_failure`；`…reports_sandbox_failure_with_command_and_evidence` 中找不到指令與工作目錄不存在的兩個事件 |

## 5. Skill 文件

以下每一項都是把「原文」整段換成「新文」。原文在目標檔案中恰好出現一次。路徑相對於 `plugins/drydock-agents/skills/dry-worker/`。

### 5.1 `SKILL.md`

Skill 明確定義 worker：它負責什麼、可以執行什麼、可以給予什麼（[定案 5](README.md#定案)）。main agent 從這三項推出怎麼使用 dry-worker，所以 S-3、S-4 與問題 3 的流程不分別加條文。

**(a) 新增一節：worker 的定義。** 放在第 1 節之前。原文（第 12 行）：

```markdown
## 1. Choose the dispatch path
```

新文：

```markdown
## What a worker is

A worker is a separate agent in a fresh session. Three things define it. Anything not listed here is not the worker's: it stays with you.

- **What it is responsible for:** the task as the request states it. The request is all the worker knows: it sees nothing from this conversation. It applies its own judgment to that task, and may report a conflict between the request and what it finds instead of finishing.
- **What it can do:** work in its private workspace. Each option you grant for a round adds to that: read and change the directories you grant in the checkout, run the command you permit, use web tools, or trigger the project's browser test. [Step 4](#4-decide-this-rounds-options) covers the options.
- **What it gives back:** its answer, the files it lists, and, for work in the checkout, the changes on disk. The harness adds warnings and errors about the round. Nothing records the commands the worker ran.

## 1. Choose the dispatch path
```

**(b) 第 6 節，測試的證據（S-1）。** 這一項修正的是事實：原文要 main agent 取用結果裡沒有的資料。原文（第 68 行）：

```markdown
- **Tests:** treat a test as verified only with evidence from tool output or a test artifact: the command, working directory, and exit code. If the worker's reply is the only evidence, mark the tests unverified.
```

新文：

```markdown
- **Changes:** for work in the checkout, read the diff. It is the record of what the worker changed.
- **Tests:** a test result in the answer is the worker's claim. Report a test as verified only after you run it yourself or check a test artifact the worker listed. Otherwise report it as unverified.
```

### 5.2 `reference/mcp.md`

**(a) 權限與結束碼（S-1）。** 原文（第 65～66 行）：

```markdown
- **Access:** `permissions.workspace_access` echoes the requested paths. The access that actually took effect shows in the worker's native tool results.
- **Exit code:** the top-level `exit_code` describes the native harness round, not any test the worker ran. Take test exit codes from the worker's tool output or a test artifact.
```

新文：

```markdown
- **Access:** `permissions.workspace_access` echoes the requested paths. It does not confirm what the native harness enforced. A path or command the harness refused appears in `warnings` when the harness reports it.
- **Exit code:** the top-level `exit_code` describes the native harness round, not any test the worker ran. The result does not record the commands the worker ran or their exit codes. A test's exit code is available only where the worker states it in the answer or in a test artifact it listed.
```

**(b) 警告與用量（S-2）。** 原文（第 67 行）：

```markdown
- **Errors:** read `error.category`, `error.code`, `error.field`, `error.detail`, and `error.remedy` when present, plus any raw or partial text in `response`. Codes mean the same as on the CLI: [Errors](cli.md#errors).
```

新文：

```markdown
- **Errors:** read `error.category`, `error.code`, `error.field`, `error.detail`, and `error.remedy` when present, plus any raw or partial text in `response`. Codes mean the same as on the CLI: [Errors](cli.md#errors).
- **Warnings:** read `warnings` even when the round completed. Each entry has `code`, `message`, `detail`, and `remedy`. Codes mean the same as on the CLI: [Errors](cli.md#errors).
- **Usage:** `usage` passes through the native harness's own numbers. On a Codex `resume` it is the running total for the session, so do not add rounds together.
```

**(c) Web（S-1）。** 原文（第 81 行）：

```markdown
`web` changes only the worker's tools. The native harness policy still decides which requests are allowed. The terminal result's `web` and `permissions.web` fields report the setting for the round. Check the worker's tool results to see whether a fetch or search actually ran.
```

新文：

```markdown
`web` changes only the worker's tools. The native harness policy still decides which requests are allowed. The terminal result's `web` and `permissions.web` fields report the setting for the round. The result does not record whether a fetch or search actually ran. When that matters, ask the worker to cite its sources in the answer.
```

### 5.3 `reference/cli.md`

**(a) 權限、結束碼、警告與用量（S-1、S-2）。** 原文（第 66～67 行）：

```markdown
- **Access:** `permissions.workspace_access` echoes the requested paths. The access that actually took effect shows in the worker's native tool results.
- **Exit code:** the top-level `exit_code` describes the native harness round, not any test the worker ran. Take test exit codes from the worker's tool output or a test artifact.
```

新文：

```markdown
- **Access:** `permissions.workspace_access` echoes the requested paths. It does not confirm what the native harness enforced. A path or command the harness refused appears in `warnings` when the harness reports it.
- **Exit code:** the top-level `exit_code` describes the native harness round, not any test the worker ran. The result does not record the commands the worker ran or their exit codes. A test's exit code is available only where the worker states it in the answer or in a test artifact it listed.
- **Warnings:** read `warnings` even when the round completed. Each entry has `code`, `message`, `detail`, and `remedy`. The codes are under [Errors](#errors).
- **Usage:** `usage` passes through the native harness's own numbers. On a Codex `resume` it is the running total for the session, so do not add rounds together.
```

**(b) 沙箱警告（W-6）。** 原文（第 78 行）：

```markdown
- A `sandbox_error` warning means a command may have failed because of the native sandbox rather than the task. `detail` quotes the command and the relevant output.
```

新文：

```markdown
- A `sandbox_error` warning means a command may have failed because of the native sandbox rather than the task. `detail` quotes the command and the relevant output. The native harness does not report every such failure, so a round without this warning can still have had one.
```

**(c) Web（S-1）。** 原文（第 89 行）：

```markdown
`--web` changes only the worker's tools. The native harness policy still decides which requests are allowed. The result's `web` and `permissions.web` fields report the setting for the round. Check the worker's tool results to see whether a fetch or search actually ran.
```

新文：

```markdown
`--web` changes only the worker's tools. The native harness policy still decides which requests are allowed. The result's `web` and `permissions.web` fields report the setting for the round. The result does not record whether a fetch or search actually ran. When that matters, ask the worker to cite its sources in the answer.
```

## 6. `docs/Dry-Mode-Worker.md`

「各家 adapter 要點與已知陷阱」的 **Codex** 段落目前有兩個項目，第二個以 `[Phase 4 驗收](../changes/20261126_phase_04_host_backend_dispatch/ACCEPTANCE.md)` 結尾（第 275 行）。在它之後、**Claude Code** 之前的空行之前，加上兩個項目：

```markdown
- 指定 `workspace_access` 時，沙箱的網路沿用專用 profile 的原生基準；`--web` 只開啟 web search，不改變沙箱的網路。網路關閉時，worker 執行的指令不能繫結 loopback 或 Unix socket，也不能啟動 Chromium。原生基準為唯讀時 `/tmp` 維持唯讀，暫存改用 `temp_dir`（設為 `TMPDIR`）。Codex 不會把可執行的指令限制在 `test_argv`。[實測紀錄](../changes/20261208_fix_codex_worker_round_issues/README.md#各項依據)
- 指令的警告來自 `codex exec --json` 的 `command_execution` 事件。結束碼非 0 且輸出含權限錯誤字樣的指令回報為 `sandbox_error`。沒有結束碼也沒有輸出的失敗指令回報為 `tool_permission_denied`：worker 要求在沙箱外執行指令，而 headless 的執行無法核准時，Codex 0.174.0 這樣回報。同一版本對不到 1 秒就因沙箱失敗的指令不輸出事件，所以沒有警告不代表沒有沙箱失敗。`resume` 回報的 `usage` 是該 session 的累計值。[設計](../changes/20261208_fix_codex_worker_round_issues/SYSTEM_DESIGN.md)
```

## 7. 驗證

實作者執行：

```bash
uv run pytest tests/unit -q
uv run pytest tests/integration/test_worker_io.py tests/integration/test_resume.py tests/integration/test_mcp.py tests/integration/test_cli.py tests/integration/test_mcp_skills.py -q
grep -rn -i -E "tool output|tool results" plugins/drydock-agents/skills/dry-worker
```

`grep` 沒有結果。

reviewer 另外執行：

```bash
uv run pytest tests -q
uv run pre-commit run --files <變更的檔案>
```

完整測試約需 14 分鐘。格式化、型別檢查與其他 pre-commit 檢查由 reviewer 執行，實作者不需要執行。

## 8. TASK-003 的修改

TASK-001 完成後，user 決定測試資料改用 mock、不保留 `evidence/`（[定案 7](README.md#定案)）。§3、§4 已改成最終的內容。這一節列出從 TASK-002 完成後的工作目錄到最終內容的確切修改，供 TASK-003 使用。

### 8.1 刪除檔案

- `tests/fixtures/native/codex/approval-rejected.stdout`
- `tests/fixtures/native/codex/sandbox-failures.stdout`

`tests/fixtures/native/codex/` 只留下原有的 `not-logged-in.stdout` 與 `not-logged-in.stderr`。

### 8.2 `tests/fixtures/native/README.md`

整個檔案換成 §3.1 的內容。

### 8.3 逐項替換

每一項都是把「原文」整段換成「新文」。原文在目標檔案中恰好出現一次。

**(1) `tests/unit/test_codex.py`：移除 `NATIVE` 常數。** 原文：

```python
NATIVE = Path(__file__).parents[1] / "fixtures" / "native" / "codex"
THREAD = "01a220a1-015e-79e1-a074-359fc76acf21"
```

新文：

```python
THREAD = "01a220a1-015e-79e1-a074-359fc76acf21"
```

**(2) `tests/unit/test_codex.py`：移除 `native_output`，加入 mock 用的常數。** 原文：

```python
def native_output(name):
    return Output((NATIVE / name).read_bytes(), b"", 0)


def command(item_id="1", event="item.completed", **fields):
```

新文：

```python
# The command events below have the shape Codex 0.174.0 emits.
SLOW = "/bin/zsh -lc 'python3 slow.py'"
BIND_FAILURE = (
    "collected item 0\n"
    "collected item 1\n"
    "Traceback (most recent call last):\n"
    '  File "/workspace/slow.py", line 8, in <module>\n'
    '    probe.bind(("127.0.0.1", 0))\n'
    "PermissionError: [Errno 1] Operation not permitted\n"
)


def command(item_id="1", event="item.completed", **fields):
```

**(3) `tests/unit/test_codex.py`：兩個測試改用 mock 的事件。** 原文：

```python
def test_codex_reports_sandbox_failure_with_command_and_evidence(task):
    result = CodexAdapter().parse(native_output("sandbox-failures.stdout"), task)
    assert result.error is None
    (warning,) = result.warnings
    assert warning.code == "sandbox_error"
    assert warning.severity == "warning"
    assert warning.detail == (
        "/bin/zsh -lc 'python3 slow.py'\n"
        "PermissionError: [Errno 1] Operation not permitted"
    )


def test_codex_reports_command_that_was_not_started(task):
    result = CodexAdapter().parse(native_output("approval-rejected.stdout"), task)
    assert result.error is None
    sandbox, denied = result.warnings
    assert sandbox.code == "sandbox_error"
    assert denied.code == "tool_permission_denied"
    heading, reason = (denied.detail or "").splitlines()
    assert heading == "/bin/zsh -lc 'python3 slow.py'"
    assert "did not start this command" in reason
```

新文：

```python
def test_codex_reports_sandbox_failure_with_command_and_evidence(task):
    result = parse_commands(
        task,
        command(
            event="item.started", command=SLOW, exit_code=None, status="in_progress"
        ),
        command(command=SLOW, aggregated_output=BIND_FAILURE),
        command(
            "2",
            command="/bin/zsh -lc 'no-such-binary --version'",
            aggregated_output="zsh:1: command not found: no-such-binary\n",
            exit_code=127,
        ),
        command(
            "3",
            command="/bin/zsh -lc ls",
            aggregated_output="Failed to create unified exec process: "
            "No such file or directory (os error 2)",
            exit_code=-1,
        ),
    )
    (warning,) = result.warnings
    assert warning.code == "sandbox_error"
    assert warning.severity == "warning"
    assert warning.detail == (
        f"{SLOW}\nPermissionError: [Errno 1] Operation not permitted"
    )


def test_codex_reports_command_that_was_not_started(task):
    result = parse_commands(
        task,
        command(command=SLOW, aggregated_output=BIND_FAILURE),
        command(
            "2",
            event="item.started",
            command=SLOW,
            exit_code=None,
            status="in_progress",
        ),
        command("2", command=SLOW, exit_code=None),
        command(
            "3",
            command="/bin/zsh -lc 'python3 -c \"print(1)\"'",
            aggregated_output="1\n",
            exit_code=0,
            status="completed",
        ),
    )
    sandbox, denied = result.warnings
    assert sandbox.code == "sandbox_error"
    assert denied.code == "tool_permission_denied"
    heading, reason = (denied.detail or "").splitlines()
    assert heading == SLOW
    assert "did not start this command" in reason
```

**(4) `src/drydock_agents/adapters/claude/error_handler.py`：`source` 的引用改指向測試資料。** 原文：

```python
        "(evidence/claude/not-logged-in.stdout); error records with status 401 "
```

新文：

```python
        "(tests/fixtures/native/claude/not-logged-in.stdout); error records with "
        "status 401 "
```

**(5) `src/drydock_agents/adapters/codex/error_handler.py`：`source` 的引用改指向測試資料。** 原文：

```python
        "Unauthorized: ...' (evidence/codex/not-logged-in.stdout), "
```

新文：

```python
        "Unauthorized: ...' (tests/fixtures/native/codex/not-logged-in.stdout), "
```

**(6) `src/drydock_agents/adapters/agy/error_handler.py`：`source` 的引用改指向測試資料。** 原文：

```python
        "(evidence/agy/), 'shared CLI server is not authenticated'",
```

新文：

```python
        "(tests/fixtures/native/agy/), 'shared CLI server is not authenticated'",
```

### 8.4 驗證

```bash
uv run pytest tests/unit -q
ls tests/fixtures/native/codex
grep -rn "evidence/" src
```

`ls` 只列出 `not-logged-in.stderr` 與 `not-logged-in.stdout`；`grep` 沒有結果。
