---
id: TASK-003
title: skill 的 reference 與文件
status: todo
depends_on: [TASK-002]
---

## 目標

skill 的 reference、根目錄的 README 與 `docs/` 依結果的新結構改寫（FR-9）。

兩份 reference 的「Read the result」整節重寫：先給出結果的 schema，再逐欄說明這個欄位告訴 main agent 什麼。main agent 讀完就知道結果裡可以取得哪些資訊（user 於 2026-12-09 的要求，見 [LLD 13.3](LLD.md#133-要改的文件)）。其餘的地方是單句的替換。

## 要修改的檔案

| 檔案 | 處數 |
| --- | --- |
| `plugins/drydock-agents/skills/dry-worker/reference/cli.md` | 4 |
| `plugins/drydock-agents/skills/dry-worker/reference/mcp.md` | 3 |
| `plugins/drydock-agents/skills/dry-worker/SKILL.md` | 1 |
| `README.md` | 1 |
| `README.zh-TW.md` | 1 |
| `docs/Dry-Mode-Worker.md` | 1 |
| `docs/Worker-Profiles.md` | 1 |
| `docs/Developer-Manual-Testing.md` | 2 |
| `docs/System-Design.md` | 4 |

共 9 個檔案、18 處。

## 實作

文字照抄，不要改寫，也不要調整前後的文字。

- 「整節替換」：把目標檔案裡從 `## Read the result` 這一行開始、到 `## Web access` 這一行之前的內容，整段換成給定的文字。`## Web access` 那一行保留，它的前面留一個空行。
- 「原文」與「改成」：把原文整段換成新的文字。

兩份 reference 的 schema 與欄位表內容相同，只有連結不同（`cli.md` 連到自己的章節，`mcp.md` 連到 `cli.md`）。兩份都給了完整的文字，各自照抄。

本任務不修改程式與測試。不要動的文件：

- `docs/Historical-Verification-Notes.md`：歷史紀錄。
- `changes/` 底下的文件：由 Claude 處理。

### `reference/cli.md`

**1. 整節替換：`## Read the result`**

````markdown
## Read the result

Monitor stdout, stderr, and the process exit code.

- **Progress:** in text mode, `start` and `resume` write one line such as `Backend: Claude Code` to stderr when the worker enters preparation. With `--json`, add `--progress` to get that line. Stdout still holds one final JSON object, and diagnostics still go to stderr.
- **Text mode:** without `--json`, stdout carries the complete answer when the round completed. For a failed or timed-out round, stdout carries the status, and stderr carries the diagnostic followed by any text in `error.raw_output`.
- **Interrupted observation:** inspect whatever outcome is available before considering a new dispatch.

### Result schema

With `--json`, a request rejected before a round produces an error-only object with exit code 2. For a round result, `--json` writes this object to stdout:

```text
{
  "status": "completed" | "failed" | "timed_out",
  "response": { "answer": string, "artifacts": string[] } | null,
  "error": Error | null,
  "warnings": Diagnostic[],
  "browser_test"?: BrowserTest,
  "backend": string,
  "session_id": string | null,
  "workspace": string | null,
  "request": {
    "model": string | null,
    "effort": string,
    "timeout_s": integer,
    "permissions": object | null
  },
  "metadata": {
    "host": "cli" | "mcp",
    "executable": string,
    "version": string | null,
    "config_dir": string | null,
    "model": string | null,
    "elapsed_s": number | null,
    "exit_code": integer | null,
    "exit_signal": integer | null,
    "usage": { "round": Counts | null, "session": Counts | null } | null
  }
}

Counts = { "input_tokens": integer, "cached_input_tokens": integer, "output_tokens": integer, "cost_usd"?: number }

Diagnostic = {
  "code": string,
  "severity": "error" | "warning",
  "message": string,
  "remedy": string,
  "detail": string | null,
  "backend": string | null,
  "field": string | null,
  "value": string | integer | boolean | null,
  "model": string | null,
  "supported": string[] | null,
  "host": string | null,
  "layer": string | null,
  "category": "incomplete" | "execution_failed" | null
}

Error = Diagnostic plus { "raw_output": string | null }

BrowserTest = { "status": string, "attempts": Attempt[] }

Attempt = { "number": integer, "status": string, "exit_code": integer | null, "log_path": string | null, "artifacts": string[] }
```

In this notation, `?` marks an optional key. A browser test round includes `browser_test`. A valid Claude session total includes `cost_usd` when a usable cost is available.

### Result fields

The outcome and the reply:

| Field | What it tells you |
| --- | --- |
| `status` | How the round ended: `completed`, `failed`, or `timed_out`. |
| `response` | On a completed round, `answer` holds the format-validated reply and `artifacts` lists paths declared by the worker. Verify each requested file in the workspace or checkout. On a failed or timed-out round, `response` is `null`, including when a browser test failed after a valid reply. |
| `error` | Why the round did not complete. `null` when it completed. |
| `warnings` | Conditions observed during the round. Read them even when the round completed. |
| `browser_test` | The test runs of a browser test round. [Browser test results](#browser-test-results) |

The session binding:

| Field | What it tells you |
| --- | --- |
| `backend`, `session_id`, `workspace` | The values to pass to `resume` to continue with the same worker. `session_id` is `null` when the native harness returned no usable session. |

`request` is what Drydock asked the native harness for. It does not confirm what the harness enforced.

| Field | What it tells you |
| --- | --- |
| `request.model` | The model asked for: this round's option, or the saved worker preference. `null` leaves the choice to the native harness. |
| `request.effort` | The effort asked for, chosen the same way. `backend_default` leaves the choice to the native harness. |
| `request.timeout_s` | The time limit of the round, in seconds. |
| `request.permissions` | The settings Drydock prepared for the harness. This is `null` if preparation failed before the settings were recorded. `web` is the web setting. `workspace_access` echoes the requested paths. The other keys depend on the backend. A path or command the harness refused appears in `warnings` when the harness reports it. |

`metadata` is how the round ran.

| Field | What it tells you |
| --- | --- |
| `metadata.host` | The entry that ran the round: `cli` or `mcp`. |
| `metadata.executable`, `metadata.version` | The native harness that ran the round, and its version. |
| `metadata.config_dir` | The dedicated profile directory the harness used. |
| `metadata.model` | The model the harness reported for the round. `null` when it reported none. |
| `metadata.elapsed_s` | How long the round took, in seconds. |
| `metadata.exit_code`, `metadata.exit_signal` | How the native harness process ended. For a runner-managed browser test, read `browser_test.attempts[].exit_code`. For worker-run tests, consult the answer or a declared test artifact. |
| `metadata.usage` | Token counts normalized from the harness output. Each scope needs complete integer counts. If neither scope is usable, `usage` is `null`. |

`metadata.usage` has two scopes with the same field names:

| Field | What it tells you |
| --- | --- |
| `round` | The counts of this round. `null` when the harness does not report them. Drydock maps Codex and agy counts to `session` only. The agy scope is inferred from observed sessions. |
| `session` | The running total of the session up to this round. Do not add the `session` of several rounds together. |
| `input_tokens` | All input the model processed, including cached input. |
| `cached_input_tokens` | The part of `input_tokens` that was read from the cache. |
| `output_tokens` | Output tokens reported by the harness. For agy, whether this includes thinking tokens is unverified. |
| `cost_usd` | The cost the harness reported, in US dollars. |

`error` and each entry of `warnings` are diagnostics:

| Field | What it tells you |
| --- | --- |
| `code` | The stable code of the condition. [Errors](#errors) |
| `severity` | `error` or `warning`. |
| `message`, `remedy` | What was observed, and what the caller can safely do next. |
| `detail` | Additional diagnostic context from the harness or runner, such as a native error message or browser test log path. |
| `field`, `value`, `supported` | The input the diagnostic is about, when there is one: its name, the value it had, and the supported values. |
| `backend`, `model`, `host`, `layer` | Where the condition was observed. |
| `category` | Set only in `error`: `incomplete` or `execution_failed`. |
| `raw_output` | Only in `error`: the raw text of the failed round when there is any, such as an unfinished answer or an answer in the wrong format. It is not a verified answer. `null` when the round left no text, or the text only repeats `detail`. |

### Errors

The fields of a diagnostic are under [Result fields](#result-fields).

- Category `incomplete` covers cases such as an invalid response format or a timeout. Category `execution_failed` marks an execution failure.
- `workspace_access_unsupported` names an access combination the native harness cannot provide.
- `tool_permission_denied` names a path or command the native harness refused. Use `field` and `detail` to find which one.
- `worker_permission_denied` means the native harness ended the round because an action needed approval that it could not ask for. `detail` names the action, its target, and the steps before the round ended. Review the partial work, then resume the session if more work is needed.
- A `sandbox_error` warning means a command may have failed because of the native sandbox rather than the task. `detail` quotes the command and the relevant output. The native harness does not report every such failure, so a round without this warning can still have had one.
````

**2. 原文**

```text
Read `browser_test.attempts` for each attempt's `exit_code`, `log_path`, and `artifacts`. The top-level `exit_code` belongs to the native harness.
```

**改成**

```text
Read `browser_test.attempts` for each attempt's `exit_code`, `log_path`, and `artifacts`. `metadata.exit_code` belongs to the native harness.
```

**3. 原文**

```text
- `response` alone carries the answer when `structured_response` is absent.
```

**改成**

```text
- A round result with `status` and without `request` and `metadata` comes from a runner before 0.6.0. On success, its answer is in `structured_response.answer`, or in `response` as text when `structured_response` is absent. Its flat `model` holds the reported model when available, otherwise the requested model. Other settings and execution details are at its top level, and its `usage` is the native harness's own object.
```

**4. 原文**

```text
The result's `web` and `permissions.web` fields report the setting for the round.
```

**改成**

```text
The result's `request.permissions.web` reports the setting for the round.
```

### `reference/mcp.md`

**5. 整節替換：`## Read the result`**

````markdown
## Read the result

Read the terminal result’s `structuredContent`. For a round, check its `status` and `error`.

### Result schema

A validation or runner error can return an object containing only `error`. When the runner returns a round result, `structuredContent` has this shape:

```text
{
  "status": "completed" | "failed" | "timed_out",
  "response": { "answer": string, "artifacts": string[] } | null,
  "error": Error | null,
  "warnings": Diagnostic[],
  "browser_test"?: BrowserTest,
  "backend": string,
  "session_id": string | null,
  "workspace": string | null,
  "request": {
    "model": string | null,
    "effort": string,
    "timeout_s": integer,
    "permissions": object | null
  },
  "metadata": {
    "host": "cli" | "mcp",
    "executable": string,
    "version": string | null,
    "config_dir": string | null,
    "model": string | null,
    "elapsed_s": number | null,
    "exit_code": integer | null,
    "exit_signal": integer | null,
    "usage": { "round": Counts | null, "session": Counts | null } | null
  }
}

Counts = { "input_tokens": integer, "cached_input_tokens": integer, "output_tokens": integer, "cost_usd"?: number }

Diagnostic = {
  "code": string,
  "severity": "error" | "warning",
  "message": string,
  "remedy": string,
  "detail": string | null,
  "backend": string | null,
  "field": string | null,
  "value": string | integer | boolean | null,
  "model": string | null,
  "supported": string[] | null,
  "host": string | null,
  "layer": string | null,
  "category": "incomplete" | "execution_failed" | null
}

Error = Diagnostic plus { "raw_output": string | null }

BrowserTest = { "status": string, "attempts": Attempt[] }

Attempt = { "number": integer, "status": string, "exit_code": integer | null, "log_path": string | null, "artifacts": string[] }
```

In this notation, `?` marks an optional key. A browser test round includes `browser_test`. A valid Claude session total includes `cost_usd` when a usable cost is available.

### Result fields

The outcome and the reply:

| Field | What it tells you |
| --- | --- |
| `status` | How the round ended: `completed`, `failed`, or `timed_out`. |
| `response` | On a completed round, `answer` holds the format-validated reply and `artifacts` lists paths declared by the worker. Verify each requested file in the workspace or checkout. On a failed or timed-out round, `response` is `null`, including when a browser test failed after a valid reply. |
| `error` | Why the round did not complete. `null` when it completed. |
| `warnings` | Conditions observed during the round. Read them even when the round completed. |
| `browser_test` | The test runs of a browser test round. [Browser test results](cli.md#browser-test-results) |

The session binding:

| Field | What it tells you |
| --- | --- |
| `backend`, `session_id`, `workspace` | The values to pass to `resume` to continue with the same worker. `session_id` is `null` when the native harness returned no usable session. |

`request` is what Drydock asked the native harness for. It does not confirm what the harness enforced.

| Field | What it tells you |
| --- | --- |
| `request.model` | The model asked for: this round's option, or the saved worker preference. `null` leaves the choice to the native harness. |
| `request.effort` | The effort asked for, chosen the same way. `backend_default` leaves the choice to the native harness. |
| `request.timeout_s` | The time limit of the round, in seconds. |
| `request.permissions` | The settings Drydock prepared for the harness. This is `null` if preparation failed before the settings were recorded. `web` is the web setting. `workspace_access` echoes the requested paths. The other keys depend on the backend. A path or command the harness refused appears in `warnings` when the harness reports it. |

`metadata` is how the round ran.

| Field | What it tells you |
| --- | --- |
| `metadata.host` | The entry that ran the round: `cli` or `mcp`. |
| `metadata.executable`, `metadata.version` | The native harness that ran the round, and its version. |
| `metadata.config_dir` | The dedicated profile directory the harness used. |
| `metadata.model` | The model the harness reported for the round. `null` when it reported none. |
| `metadata.elapsed_s` | How long the round took, in seconds. |
| `metadata.exit_code`, `metadata.exit_signal` | How the native harness process ended. For a runner-managed browser test, read `browser_test.attempts[].exit_code`. For worker-run tests, consult the answer or a declared test artifact. |
| `metadata.usage` | Token counts normalized from the harness output. Each scope needs complete integer counts. If neither scope is usable, `usage` is `null`. |

`metadata.usage` has two scopes with the same field names:

| Field | What it tells you |
| --- | --- |
| `round` | The counts of this round. `null` when the harness does not report them. Drydock maps Codex and agy counts to `session` only. The agy scope is inferred from observed sessions. |
| `session` | The running total of the session up to this round. Do not add the `session` of several rounds together. |
| `input_tokens` | All input the model processed, including cached input. |
| `cached_input_tokens` | The part of `input_tokens` that was read from the cache. |
| `output_tokens` | Output tokens reported by the harness. For agy, whether this includes thinking tokens is unverified. |
| `cost_usd` | The cost the harness reported, in US dollars. |

`error` and each entry of `warnings` are diagnostics:

| Field | What it tells you |
| --- | --- |
| `code` | The stable code of the condition. [Errors](cli.md#errors) |
| `severity` | `error` or `warning`. |
| `message`, `remedy` | What was observed, and what the caller can safely do next. |
| `detail` | Additional diagnostic context from the harness or runner, such as a native error message or browser test log path. |
| `field`, `value`, `supported` | The input the diagnostic is about, when there is one: its name, the value it had, and the supported values. |
| `backend`, `model`, `host`, `layer` | Where the condition was observed. |
| `category` | Set only in `error`: `incomplete` or `execution_failed`. |
| `raw_output` | Only in `error`: the raw text of the failed round when there is any, such as an unfinished answer or an answer in the wrong format. It is not a verified answer. `null` when the round left no text, or the text only repeats `detail`. |

Codes mean the same as on the CLI: [Errors](cli.md#errors).
````

**6. 原文**

```text
- `response` alone carries the answer when `structured_response` is absent.
```

**改成**

```text
- A round result with `status` and without `request` and `metadata` comes from a server before 0.6.0. On success, its answer is in `structured_response.answer`, or in `response` as text when `structured_response` is absent. Its flat `model` holds the reported model when available, otherwise the requested model. Other settings and execution details are at its top level, and its `usage` is the native harness's own object.
```

**7. 原文**

```text
The terminal result's `web` and `permissions.web` fields report the setting for the round.
```

**改成**

```text
The terminal result's `request.permissions.web` reports the setting for the round.
```

### `SKILL.md`

**8. 原文**

```text
- **Failure:** keep any partial response, and report the diagnostic and its remedy to the user.
```

**改成**

```text
- **Failure:** keep any text in `error.raw_output` (in older round results, `response`), and report the diagnostic and its remedy to the user.
```

### `README.md`

**9. 原文**

```text
Successful JSON and MCP results include `structured_response` with the complete answer and any worker-declared artifact paths.
```

**改成**

```text
Successful JSON and MCP results include `response` with the complete answer and any worker-declared artifact paths.
```

### `README.zh-TW.md`

**10. 原文**

```text
成功的 JSON 或 MCP 結果會在 `structured_response` 附上全文及 worker 聲明的產物路徑。
```

**改成**

```text
成功的 JSON 或 MCP 結果會在 `response` 附上全文及 worker 聲明的產物路徑。
```

### `docs/Dry-Mode-Worker.md`

**11. 原文**

```text
`resume` 回報的 `usage` 是該 session 的累計值。
```

**改成**

```text
Codex 只回報 session 的累計用量；有可用數字時，`metadata.usage.session` 是累計值，`metadata.usage.round` 是 `null`。
```

### `docs/Worker-Profiles.md`

**12. 原文**

```text
結果的 `config_dir` 可確認使用的專用目錄。
```

**改成**

```text
結果的 `metadata.config_dir` 可確認使用的專用目錄。
```

### `docs/Developer-Manual-Testing.md`

**13. 原文**

```text
且 `config_dir` 對應所選 backend。確認 `response` 等於 `structured_response.answer`，並且 `structured_response.artifacts` 是字串陣列。
```

**改成**

```text
且 `metadata.config_dir` 對應所選 backend。確認 `response.answer` 是完整的回答，並且 `response.artifacts` 是字串陣列。
```

**14. 原文**

```text
核對 `structured_response.artifacts` 中聲明的路徑
```

**改成**

```text
核對 `response.artifacts` 中聲明的路徑
```

### `docs/System-Design.md`

前兩處在模組清單的程式碼區塊裡，行首的空白要保留。

**15. 原文**

```text
        schemas.py              Task、輪次結果與錯誤格式
```

**改成**

```text
        schemas.py              請求、工作紀錄、對外的結果與統一的 usage schema
        usage.py                各 adapter 填寫 usage schema 的共用工具
```

**16. 原文**

```text
            output.py           原生結果、session、使用量與警告
            error_handler.py    這家原生錯誤對應的規則表
```

**改成**

```text
            output.py           原生結果、session 與警告
            error_handler.py    這家原生錯誤對應的規則表
            usage.py            這家原生用量對照到統一的 usage schema
```

**17. 原文**

```text
`output.py` 解析原生回覆；
```

**改成**

```text
`output.py` 解析原生回覆；原生用量由各家 `usage.py` 對照到統一的 usage schema；
```

**18. 原文**

```text
[原生錯誤對應](../changes/20261205_per_adapter_error_mapping/SYSTEM_DESIGN.md)
```

**改成**

```text
[原生錯誤對應](../changes/20261205_per_adapter_error_mapping/SYSTEM_DESIGN.md) · [結果結構與用量](../changes/20261208_result_structure_and_usage/SYSTEM_DESIGN.md)
```

## 驗收條件

- [ ] 本任務變更的檔案只有上表列出的 9 個。
- [ ] `grep -rn "structured_response" README.md README.zh-TW.md plugins docs` 只剩兩行：`reference/cli.md` 與 `reference/mcp.md` 說明舊版結果的各一行。
- [ ] ``rg -F 'top-level `exit_code`' plugins`` 沒有結果。
- [ ] ``rg -F 'result' plugins | rg -F '`web` and `permissions.web`'`` 沒有結果。
- [ ] `reference/cli.md` 的 `### Errors` 底下原有的五個項目（從 ``- Category `incomplete` `` 開始）逐字保留。
- [ ] 比對 CLI 與 MCP 的 `Result schema` 及欄位表，確認型別、可省略的鍵與欄位語意一致。核對成功、瀏覽器測試失敗及派工前拒絕三種情況，確認都能從各入口的說明找到對應結果。
- [ ] `uv run pytest -q` 通過，沒有失敗。完整的測試約需 5 到 10 分鐘。
- [ ] 不要 commit，不要執行 pre-commit，不要執行 git 指令；回報變更檔案清單與測試結果，交給 review（見 [README 的流程](README.md#流程)）。

原文或章節的標題在目標檔案中找不到、或出現不只一次時，停下來回報確切位置，不要自行調整。
