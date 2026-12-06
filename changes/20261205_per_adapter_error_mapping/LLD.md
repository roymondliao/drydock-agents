# LLD：原生錯誤對應改由各 adapter 的 error handler 負責

狀態：設計完成，待實作（2026-12-06）。行號以 `main` 的 `ee16bf0` 為準。

本文件是實作依據。規則表以 Python 寫出，**照抄即可**；說法、順序、`field`、`layer` 都不要自行調整。若發現本文件與程式現況不符，停下來回報，不要猜。

## 1. 現有接線

| 位置 | 內容 |
| --- | --- |
| `src/drydock_agents/core/errors.py:367` | `native_auth_failure(detail)`：三家共用的登入失敗 regex |
| `src/drydock_agents/adapters/claude/output.py:19` | `_native_error(message, task, *, resume)`：`if/elif` 對應 |
| `src/drydock_agents/adapters/claude/output.py:186` | `parse_result` 呼叫 `_native_error`（錯誤文字在 `:185` 組出） |
| `src/drydock_agents/adapters/claude/output.py:231` | `parse_json_result`（stdout 不是 JSON 時）呼叫 `_native_error` |
| `src/drydock_agents/adapters/codex/output.py:15` | `_native_error(detail, task)`：`if/elif` 對應 |
| `src/drydock_agents/adapters/codex/output.py:209`、`:214` | `parse_jsonl_result` 的兩處呼叫 |
| `src/drydock_agents/adapters/agy/diagnostics.py:10`、`:59` | `native_error(detail, task)`、`failure_detail(native_error, stderr)` |
| `src/drydock_agents/adapters/agy/output.py:4`、`:143`、`:148` | 匯入與兩處呼叫 `native_error` |
| `src/drydock_agents/adapters/agy/workspace_access.py:4`、`:100`、`:105`、`:112` | 權限查詢：匯入、兩處 `native_auth_failure`、一處 `native_error` |

## 2. `src/drydock_agents/core/error_rules.py`（新增）

公開介面與語意如下。內部寫法可自行決定，但語意必須相同。

```python
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Literal

from drydock_agents.core.errors import Diagnostic, diagnostic
from drydock_agents.core.schemas import TaskResult

UNVERIFIED = "unverified: carried over from the rules before this change"


@dataclass(frozen=True)
class NativeError:
    text: str
    fields: Mapping[str, object] = dataclass_field(default_factory=dict)
    resume: bool = False


Matcher = Callable[[NativeError], bool]


@dataclass(frozen=True)
class ErrorRule:
    code: str
    when: Matcher
    source: str
    field: Literal["model", "effort", "session_id"] | None = None
    layer: str = "harness"
    include_model: bool = True
    context: Mapping[str, object] = dataclass_field(default_factory=dict)
```

`ErrorRule` 有一個名為 `field` 的屬性，在 class 本體中會遮蔽 `dataclasses.field`，所以 `dataclasses.field` 必須以別名 `dataclass_field` 匯入並使用。

條件函式：

| 函式 | 成立條件 |
| --- | --- |
| `contains(*phrases: str)` | `native.text.lower()` 含任一 phrase（子字串，**沒有**字詞邊界）。phrase 一律寫小寫 |
| `starts_with(prefix: str)` | `native.text.lower().startswith(prefix)`（不去除前後空白）。prefix 寫小寫 |
| `pattern(regex: str)` | `re.search(regex, native.text, re.IGNORECASE)` 有結果 |
| `field_in(name: str, *values: object)` | `native.fields.get(name)` 是 tuple 時，任一元素在 `values` 中；否則該值在 `values` 中。欄位不存在時不成立 |
| `all_of(*matchers)` | 全部成立 |
| `any_of(*matchers)` | 任一成立 |
| `resuming(matcher)` | `native.resume` 為真且 `matcher` 成立 |

`contains` 與 `starts_with` 用來照搬 `main` 中 `phrase in text.lower()` 與 `text.lower().startswith(...)` 的寫法，結果必須與 `main` 一致。`pattern` 只用於新的登入規則。

```python
def classify(rules: Sequence[ErrorRule], native: NativeError, task: TaskResult) -> Diagnostic:
    ...

def matches(rules: Sequence[ErrorRule], code: str, native: NativeError) -> bool:
    ...
```

`classify()`：

1. 取 `rules` 中第一條 `when(native)` 成立的規則。
2. 沒有規則成立時，回傳 `diagnostic("worker_failed", detail=native.text, backend=task.backend, host=task.host, layer="harness", field=None, value=None, model=task.model)`。
3. 有規則成立時，回傳 `diagnostic(rule.code, **kwargs)`，`kwargs` 依序為：
   - `detail=native.text`、`backend=task.backend`、`host=task.host`、`layer=rule.layer`、`field=rule.field`；
   - `value`：`rule.field == "model"` 時為 `task.model`，`"effort"` 時為 `task.effort`，其他為 `None`；
   - `rule.include_model` 為真時加上 `model=task.model`；
   - 最後合併 `rule.context`。

`matches()`：`rules` 中任一條 `code == code` 且 `when(native)` 成立的規則就回傳 `True`，不考慮順序。

## 3. Claude

### 3.1 `src/drydock_agents/adapters/claude/error_handler.py`（新增）

```python
RULES: tuple[ErrorRule, ...] = (
    ErrorRule(
        "authentication_failed",
        any_of(
            field_in("api_error", "no_credential", "authentication_failed"),
            field_in("api_error_status", 401),
            field_in("error_statuses", 401),
        ),
        source="Claude Code 2.1.337 JSON result: api_error no_credential "
        "(evidence/claude/not-logged-in.stdout); error records with status 401 "
        "(errors[] items and the error object)",
        layer="model_service",
    ),
    ErrorRule(
        "isolation_unavailable",
        all_of(
            contains("sandbox"),
            contains("unavailable", "required", "failed", "operation not permitted"),
        ),
        source=UNVERIFIED,
        layer="bash_sandbox",
    ),
    ErrorRule(
        "authentication_failed",
        pattern(
            r"\bAPI Error:\s*401\b|\bauthentication_error\b|\bnot logged in\b"
            r"|please run /login|\bfailed to authenticate\b"
        ),
        source="Claude Code 2.1.337 messages: 'Not logged in · Please run /login', "
        "'API Error: 401 Invalid API key · Please run /login', "
        "'Failed to authenticate. API Error: 401 ...', API body type authentication_error",
        layer="model_service",
    ),
    ErrorRule(
        "resume_session_unavailable",
        resuming(
            contains(
                "no conversation found",
                "no session found",
                "session not found",
                "could not find session",
                "unable to find session",
            )
        ),
        source=UNVERIFIED,
        field="session_id",
    ),
    ErrorRule(
        "model_unavailable",
        contains(
            "model not found",
            "model does not exist",
            "access to it",
            "access to model",
            "model is not available",
            "model_not_found",
            "invalid model",
        ),
        source=UNVERIFIED,
        layer="model_service",
    ),
    ErrorRule(
        "model_connection_failed",
        contains("failed to connect", "unable to connect", "econn", "network error"),
        source=UNVERIFIED,
        layer="model_service",
    ),
    ErrorRule(
        "unsupported_effort",
        all_of(
            contains("effort"),
            contains("invalid", "unsupported", "not supported", "unknown"),
        ),
        source=UNVERIFIED,
        field="effort",
    ),
)


def native_error(native: NativeError, task: TaskResult) -> Diagnostic:
    return classify(RULES, native, task)
```

注意：Claude 的 `model_unavailable` **沒有** `field`（`main` 只為 effort 與 session 設 `field`），不要加上 `field="model"`。

### 3.2 `src/drydock_agents/adapters/claude/output.py`

- 刪除 `_native_error`，以及 `native_auth_failure` 的匯入。
- 新增 `_error_fields(data: dict) -> dict[str, object]`，只取出欄位、不判斷意思：
  - `data["api_error"]` 是 `str` 時，放入 `"api_error"`；
  - `data["api_error_status"]` 是 `int` 且不是 `bool` 時，放入 `"api_error_status"`；
  - 收集錯誤紀錄的 `status`：`data["errors"]` 是 list 時，取其中為 dict 的項目；`data["error"]` 是 dict 時，也取它本身。這些 dict 中 `status` 是 `int`（不是 `bool`）的，依 `errors[]` 在前、`error` 在後的順序收集，有任何一個就以 tuple 放入 `"error_statuses"`。
  - `error` 物件也要收集：`main` 中 `error: {"status": 401, ...}` 經 `native_error_text` 轉成文字 `status: 401`，被舊的共用 regex 判為登入失敗（既有測試 `test_worker_io.py::test_claude_diagnostic_credential_continuations_at_public_entries[both-*]`）。只看 `errors[]` 會讓這個案例變成 `worker_failed`。
- `parse_result`（`:186`）改為：
  ```python
  error = native_error(
      NativeError(
          message or f"Claude exited with status {output.returncode}.",
          _error_fields(data),
          resume,
      ),
      task,
  )
  ```
  `:185` 組錯誤文字的方式不變，所以 `detail` 不變。
- `parse_json_result`（`:231`）改為 `native_error(NativeError(detail or f"Claude exited with status {output.returncode}.", resume=resume), task)`。其後 `error.code != "worker_failed"` 的判斷不變。

## 4. Codex

### 4.1 `src/drydock_agents/adapters/codex/error_handler.py`（新增）

`layer` 全部為預設的 `"harness"`，與 `main` 相同。

```python
RULES: tuple[ErrorRule, ...] = (
    ErrorRule(
        "resume_session_unavailable",
        contains("no rollout found", "thread not found", "session not found"),
        source=UNVERIFIED,
        field="session_id",
    ),
    ErrorRule(
        "authentication_failed",
        pattern(
            r"\b401 Unauthorized\b|\bnot signed in\b|\bcodex login\b"
            r"|\bno codex credentials were found\b"
        ),
        source="Codex CLI 0.174.0 messages: turn.failed 'unexpected status 401 "
        "Unauthorized: ...' (evidence/codex/not-logged-in.stdout), "
        "'Not signed in. Please run 'codex login' ...', 'no Codex credentials were found'",
    ),
    ErrorRule(
        "isolation_unavailable",
        all_of(contains("sandbox"), contains("failed", "not permitted", "unavailable")),
        source=UNVERIFIED,
    ),
    ErrorRule(
        "unsupported_effort",
        all_of(
            contains(
                "reasoning_effort",
                "reasoning effort",
                "reasoning.effort",
                "reasoningeffortparam",
            ),
            contains("invalid", "unsupported", "not supported", "unknown"),
        ),
        source=UNVERIFIED,
        field="effort",
    ),
    ErrorRule(
        "model_unavailable",
        all_of(
            contains("model"),
            contains(
                "unsupported",
                "not supported",
                "not found",
                "model_not_found",
                "invalid model",
            ),
        ),
        source=UNVERIFIED,
        field="model",
    ),
    ErrorRule(
        "configuration_invalid",
        all_of(contains("config"), contains("invalid", "error", "failed")),
        source=UNVERIFIED,
        include_model=False,
        context={
            "reason": "the harness rejected its native settings",
            "setting": "the native settings and the requested model/effort",
            "path": "Codex config.toml",
        },
    ),
    ErrorRule(
        "model_connection_failed",
        contains(
            "error sending request",
            "failed to connect",
            "connection refused",
            "dns error",
            "network error",
        ),
        source=UNVERIFIED,
    ),
)


def native_error(native: NativeError, task: TaskResult) -> Diagnostic:
    return classify(RULES, native, task)
```

`configuration_invalid` 在 `main` 中呼叫 `diagnostic()` 時不帶 `field`、`value`、`model`。`classify()` 傳入的 `field=None`、`value=None` 與不帶相同；`include_model=False` 讓 `model` 也不帶。

### 4.2 `src/drydock_agents/adapters/codex/output.py`

- 刪除 `_native_error`，以及 `native_auth_failure` 的匯入。
- `:209` 改為 `native_error(NativeError(details or f"Codex exited with status {output.returncode}."), task)`。
- `:214` 改為 `native_error(NativeError(stderr), task)`。
- 其餘不變。

## 5. agy

### 5.1 `src/drydock_agents/adapters/agy/error_handler.py`（由 `diagnostics.py` 改名）

用 `git mv src/drydock_agents/adapters/agy/diagnostics.py src/drydock_agents/adapters/agy/error_handler.py`，保留 `failure_detail` 不變，刪除 `native_auth_failure` 的匯入（保留 `native_error_text`，`failure_detail` 仍使用），`native_error` 改寫如下。`layer` 全部為預設的 `"harness"`。

```python
RULES: tuple[ErrorRule, ...] = (
    ErrorRule(
        "agy_profile_unavailable",
        all_of(
            starts_with("failed to start: open "),
            contains("operation not permitted", "permission denied"),
        ),
        source=UNVERIFIED,
    ),
    ErrorRule(
        "resume_session_unavailable",
        all_of(
            contains("conversation"),
            contains("not found", "failed to resume", "failed to load", "does not exist"),
        ),
        source=UNVERIFIED,
        field="session_id",
    ),
    ErrorRule(
        "unsupported_effort",
        any_of(
            contains("invalid --effort"),
            all_of(contains("effort"), contains("does not support", "conflict")),
        ),
        source=UNVERIFIED,
        field="effort",
    ),
    ErrorRule(
        "model_unavailable",
        contains("invalid model selection"),
        source=UNVERIFIED,
        field="model",
    ),
    ErrorRule(
        "authentication_failed",
        pattern(r"\bauthentication required\b|\bauthentication failed\b|\bnot authenticated\b"),
        source="agy 1.5.25 messages: stderr 'Error: authentication required. Run 'agy' "
        "to log in, then retry.', result error 'authentication failed or timed out' "
        "(evidence/agy/), 'shared CLI server is not authenticated'",
    ),
    ErrorRule(
        "isolation_unavailable",
        all_of(
            contains("sandbox"),
            contains("failed to initialize", "failed to start", "unavailable"),
        ),
        source=UNVERIFIED,
    ),
    ErrorRule(
        "worker_start_failed",
        starts_with("failed to start:"),
        source=UNVERIFIED,
    ),
)


def native_error(native: NativeError, task: TaskResult) -> Diagnostic:
    return classify(RULES, native, task)


def auth_failure(text: str) -> bool:
    return matches(RULES, "authentication_failed", NativeError(text))
```

### 5.2 呼叫端

- `adapters/agy/output.py:4`：改從 `drydock_agents.adapters.agy.error_handler` 匯入 `failure_detail`、`native_error`。
- `adapters/agy/output.py:143`：`native_error(NativeError(detail or f"agy exited with status {output.returncode} ({status})."), task)`。
- `adapters/agy/output.py:148`：`native_error(NativeError(detail), task)`。
- `adapters/agy/workspace_access.py:4`：改從 `error_handler` 匯入 `auth_failure`、`failure_detail`、`native_error`；刪除 `native_auth_failure` 的匯入。
- `adapters/agy/workspace_access.py:100`、`:105`：`native_auth_failure(...)` 改為 `auth_failure(...)`，參數不變。
- `adapters/agy/workspace_access.py:112`：`native_error(NativeError(detail), task)`。

## 6. `src/drydock_agents/core/errors.py`

只刪除一個函式：`native_auth_failure`，即 `:367`～`:376` 這 10 行，以及它之後多出的一個空行（刪除後 `native_error_text` 與 `tool_denied_warning` 之間保持兩個空行）。

```python
def native_auth_failure(detail: str) -> bool:
    return bool(
        re.search(
            r"(?im)\b(?:(?:api error|http(?: status)?|status(?:_code)?|code)\s*:?\s*401|401 unauthorized)\b"
            r"|\b(?:authentication_error|invalid_api_key|invalid api key|please run /login|"
            r"please log in|not logged in|not authenticated|authentication required|login required)\b"
            r"|^(?:unauthorized|unauthenticated)\.?$",
            detail,
        )
    )
```

`core/errors.py` 其他內容**一律不動**，包括：

| 保留項目 | 保留原因（變更後的使用者） |
| --- | --- |
| `import re` | `_AUTHORIZATION_HEADER`、`native_credential_line`、`redact_native_detail` 仍使用 |
| `_MESSAGES` 的所有錯誤碼、`diagnostic()`、`Diagnostic` | 規則表的 `code` 都要在 `_MESSAGES` 中；`classify()` 呼叫 `diagnostic()` |
| `native_error_text` | Claude、Codex 的 `output.py`；agy 的 `workspace_access.py`、`error_handler.py`（`failure_detail`） |
| `native_credential_line` | Claude `output.py` |
| `redact_native_detail`、`redact_authorization_headers` | `core/runner.py`、Claude `output.py` |
| `tool_denied_warning`、`sandbox_failure_warning` | 三家 `output.py` 的警告 |

`native_auth_failure` 目前在四個檔案被匯入：`adapters/claude/output.py`、`adapters/codex/output.py`、`adapters/agy/diagnostics.py`、`adapters/agy/workspace_access.py`。這些匯入分別在 TASK-002、TASK-003、TASK-004 移除；本節（TASK-005）刪除函式時，`src/` 中應已沒有任何引用。

## 7. `docs/System-Design.md`

- 目錄樹 `core/` 下、`errors.py` 之後加一行：`error_rules.py          原生錯誤對應的規則機制（規則表、條件、依序比對）`。
- 目錄樹 `<claude|codex|agy>/` 下：
  - `output.py` 的說明改為 `原生結果、session、使用量與警告`；
  - 新增 `error_handler.py       這家原生錯誤對應的規則表`（放在 `output.py` 之後）；
  - 刪除 `diagnostics.py      Agy 共用的原生錯誤解析` 這一行。
- `:133` 的段落改為：「各家的 `adapter.py` 用本輪輸入組合 workspace 規則與 web 設定，再交給 Core 執行。`output.py` 解析原生回覆；原生錯誤對到哪個錯誤碼由各家 `error_handler.py` 的規則表決定，Agy 的權限查詢也使用同一份規則；串流與續接交握由 protocol 處理。」連結 `[Agy 診斷](../src/drydock_agents/adapters/agy/diagnostics.py)` 改為 `[原生錯誤對應](../changes/20261205_per_adapter_error_mapping/SYSTEM_DESIGN.md)`，其餘連結不變。

## 8. 測試資料

把 `changes/20261205_per_adapter_error_mapping/evidence/` 的三個資料夾**原樣複製**到 `tests/fixtures/native/`（`claude/`、`codex/`、`agy/`，各含 `not-logged-in.stdout`、`not-logged-in.stderr`）。

- 位元組必須與 `evidence/` 相同。pre-commit 的 trailing-whitespace／end-of-file 類 hook 若會改動這些檔案，在 `.pre-commit-config.yaml` 對 `^tests/fixtures/native/` 加上 exclude；完成後以 `cmp` 確認與 `evidence/` 相同。
- 新增 `tests/fixtures/native/README.md`，內容為 [INVENTORY.md](INVENTORY.md) 的「真實輸出」表（案例、版本、指令、退出碼），並說明：harness 改措辭時，用同樣方式取得新輸出、新增案例，舊案例在舊版仍受支援時保留。

## 9. 修改既有 fixture

`tests/fixtures/profile_worker.py:89-91` 在 `FIXTURE_EXPIRED` 時對**所有** backend 印出 `HTTP 401 unauthorized`。這不是 Claude 會輸出的訊息，變更後 Claude 的這個案例（`tests/integration/test_worker_profiles.py:167` 的 `("claude", "expired", ...)`）會變成 `worker_failed`。改為依 backend 印出真實訊息：

| backend | stderr | 依據 |
| --- | --- | --- |
| `claude` | `Login expired · Please run /login` | Claude Code 2.1.337 執行檔字串 |
| `codex` | `unexpected status 401 Unauthorized: Missing bearer or basic authentication in header` | `evidence/codex/` |
| `agy` | `Error: authentication required. Run 'agy' to log in, then retry.` | `evidence/agy/` |

退出碼維持 1。此修改屬於 **TASK-002**：Claude 改用新規則後這個案例立即失敗，必須和 TASK-002 放在同一個 commit，才不會留下測試失敗的中間 commit。這是本次唯一允許修改的既有測試檔；其他既有測試必須不修改即通過。若其他既有測試失敗，停下來回報，不要改測試。

## 10. 新增測試

### 10.1 `tests/unit/test_error_rules.py`

| 測試 | 內容 |
| --- | --- |
| 第一條成立的規則勝出 | 兩條規則都成立時取第一條 |
| 沒有規則成立 | 回 `worker_failed`，`layer == "harness"`，`detail == native.text`，`model == task.model` |
| `value` 取值 | `field="model"` 取 `task.model`；`"effort"` 取 `task.effort`；`"session_id"` 為 `None` |
| `include_model=False` 與 `context` | 結果的 `model` 為 `None`；`context` 的值進入訊息（以 `configuration_invalid` 驗證） |
| `contains` | 不分大小寫；子字串無字詞邊界（`"econn"` 命中 `"ECONNREFUSED"`） |
| `starts_with` | 只比對開頭 |
| `field_in` | 純量值、tuple 欄位、欄位不存在三種情況 |
| `resuming` | `resume=False` 時不成立 |
| `matches` | 不受順序影響；只看指定的 code |

### 10.2 `tests/unit/test_error_handlers.py`

對三家的 `RULES` 檢查：每條規則的 `source` 非空；每個 `code` 都在 `core/errors.py` 的 `_MESSAGES` 中；`code == "authentication_failed"` 的規則 `source != UNVERIFIED`。

### 10.3 `tests/unit/test_native_auth.py`

透過各家 `Adapter.parse(output, task)` 測試（不要直接呼叫 `classify`），對應 README 行為變更表：

| 測試 | README # |
| --- | --- |
| 三份 `tests/fixtures/native/<backend>/not-logged-in.*`（退出碼 1）都是 `authentication_failed` | — |
| Claude 真實 stdout 搭配 stderr `Warning: no stdin data received in 3s, proceeding without it. If piping from a slow command, redirect stdin explicitly: < /dev/null to skip, or wait longer.` 仍是 `authentication_failed`，`layer == "model_service"` | 1 |
| Claude JSON result（`is_error: true`、`result: "Request rejected"`）分別帶 `api_error: "authentication_failed"`、`api_error: "no_credential"`、`api_error_status: 401`、`errors: [{"status": 401, "message": "Request was rejected"}]`、`error: {"status": 401, "message": "Request was rejected"}`，都是 `authentication_failed` | 1 |
| Claude `api_error: "rate_limit"`、`api_error_status: 429` 不是 `authentication_failed` | 1 |
| Claude stderr `Failed to authenticate.` 是 `authentication_failed` | 2 |
| Codex stderr `Not signed in. Please run 'codex login' to sign in with ChatGPT`、`no Codex credentials were found` 都是 `authentication_failed` | 3 |
| agy 真實 stdout、空 stderr 是 `authentication_failed` | 4 |
| 三家各以 #5 的每個說法為唯一錯誤文字（Claude、Codex 放在 stderr；agy 放在 result 的 `error`，`status: "ERROR"`），結果都是 `worker_failed` | 5 |
| #6、#7、#8 的每個說法，對該 adapter 都是 `worker_failed` | 6、7、8 |
| Codex stderr `HTTP 401 Unauthorized` 仍是 `authentication_failed`（既有測試已涵蓋，不需重複） | — |

## 11. 驗證

依序執行，全部通過才算完成：

```bash
uv run pytest tests/unit -q
uv run pytest tests -q          # 約 13 分鐘
uv run pre-commit run --files <所有變更與新增的檔案>
for b in claude codex agy; do for s in stdout stderr; do
  cmp changes/20261205_per_adapter_error_mapping/evidence/$b/not-logged-in.$s tests/fixtures/native/$b/not-logged-in.$s
done; done
grep -rn "native_auth_failure\|adapters.agy.diagnostics" src tests docs   # 應無結果
```
