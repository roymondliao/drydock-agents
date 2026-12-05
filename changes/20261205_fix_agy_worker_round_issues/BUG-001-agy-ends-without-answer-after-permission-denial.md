# BUG-001：agy 的工具權限被拒後，session 直接結束、沒有最終答覆

## 摘要

agy worker 呼叫 `read_file` 讀取授權範圍外的檔案，被權限檢查拒絕。拒絕訊息要求 worker「Proceed without performing this action」，但 session 在這一步之後就結束，模型沒有再得到任何一個回合，沒有輸出最終答覆。Drydock 收到空的回應，回報 `response_schema_invalid`（`Invalid JSON: EOF while parsing a value at line 1 column 0`）。

結果：worker 已完成約 280 秒的實作工作（7 個檔案的修改、測試執行），但 host 拿不到任何答覆；要知道發生什麼事，只能去讀 agy 的 brain transcript。

## 預期行為

擇一即可：

1. 權限被拒後，agy 仍讓模型繼續下一個回合，最後產生符合 schema 的答覆（拒絕訊息本身就要求模型繼續）。
2. 若 session 確實因權限拒絕而結束，Drydock 回報明確的錯誤，例如 `category: permission`，`detail` 指出被拒的工具與路徑，而不是 JSON 解析錯誤。

> 2026-12-05 調查後：第 1 項是 agy 的設計，Drydock 無法改變，只能採第 2 項。見[調查結果](#調查結果2026-12-05)。

## 重現條件

- Backend：agy 1.5.24（`gemini-4-neon-medium`，effort `medium`）。
- `start` 帶 `workspace_access`（worktree、temp_dir、runtime_dirs、test_argv）與 `browser: true`，`timeout_s: 2700`。
- worker 在 round 中呼叫 `read_file`，目標路徑不在 worktree、temp_dir、runtime_dirs 內。本例是 `/Users/yuyuliao/.drydock-agents/agy/.cache/pre-commit/pre-commit.log`（pre-commit 失敗時印出的 log 路徑，見 [BUG-003](BUG-003-git-unusable-in-agy-sandbox.md)）。

可能的最小重現：給 agy 一個 task，要求它讀取 worktree 外的某個檔案，讀不到時繼續並回覆「done」。觀察 round 是否有最終答覆。

## 發生過程

Session `2aa9f9ff-663d-47f1-9f44-01d6f18eb645`，transcript 位於 `~/.drydock-agents/agy/.gemini/antigravity-cli/brain/2aa9f9ff-663d-47f1-9f44-01d6f18eb645/.system_generated/logs/transcript.jsonl`（共 59 行，step 0～58）。

| Step | 時間（UTC） | 內容 |
| --- | --- | --- |
| 0 | 15:27 | USER_INPUT：task、context、requirements，以及 Drydock 附加的 browser launcher 指令 |
| 1～51 | 15:27～15:31 | 讀文件、修改 7 個檔案、新增 1 個測試檔 |
| 52 | 15:31 | 背景執行 `pytest tests/unit ...`，exit code 1（7 個失敗全是 sandbox 權限造成，見 BUG-003） |
| 54 | 15:31 | `grep`，exit code 0 |
| 55～56 | 15:31:48～15:32:03 | `pre-commit run --files ...`，exit code 1：`FatalError: git failed` |
| 57 | 15:32:03 | 模型呼叫 `read_file` 讀 pre-commit log |
| 58 | 15:32:11 | `status: ERROR`：`permission check failed for read_file ...: user denied permission ... Proceed without performing this action.` |
| — | — | transcript 到此結束，沒有 step 59，也沒有任何 `PLANNER_RESPONSE` |

同一時間（15:32:11），step 52 的背景工作完成通知寫入 `.system_generated/messages/fccc6a82-....json`，`messages/undelivered/fccc6a82-...` 是 0 byte 的檔案，表示這則通知沒有送達模型。是否和 session 提前結束有關，尚未確認。

Drydock 的結果（節錄）：

```json
{
  "status": "failed",
  "elapsed_s": 281.2,
  "exit_code": 0,
  "response": "",
  "structured_response": null,
  "error": {
    "code": "response_schema_invalid",
    "detail": "Invalid JSON: EOF while parsing a value at line 1 column 0",
    "layer": "response",
    "category": "incomplete"
  },
  "browser_test": {"status": "not_run", "attempts": []}
}
```

注意：agy 的 `exit_code` 是 0，但沒有任何輸出。

## 影響

- 已完成的工作仍留在 worktree，但 host 只看到「schema 不符」，無法判斷 worker 做到哪裡、為什麼停。
- browser test 沒有執行（`not_run`），但原因不是 browser 功能本身。
- Host 只能用 `resume` 再送一輪，重新說明狀態。

## 可能相關的先前紀錄（未驗證）

同一個 repo 稍早（成本計價修正的 TASK-005）也出現過 agy round 執行約 42 分鐘後回傳空的回應。當時沒有保存 transcript 分析，無法確認是否是同一原因。

## 調查結果（2026-12-05）

### 結論

session 結束是 agy 刻意的設計：headless 模式無法詢問使用者，權限判定為「需要詢問」（ask）的工具會被自動拒絕，然後這一輪直接結束。被明確 deny 規則擋下的工具則不同：模型會收到工具錯誤並繼續，最後正常回覆。agy 在結束時明確回報了原因，但 Drydock 沒有讀取這些訊號，把空的回應拿去做 schema 驗證，所以 host 只看到 JSON 解析錯誤。

- **agy 端**：行為無法由 Drydock 改變。把結果標成 `status: SUCCESS` 會誤導，但被拒的工具與原因都有輸出。
- **Drydock 端（真正要修的地方）**：沒有讀 `denied_actions`、stderr 與被拒步驟的事件。

### 最小重現

在本機以 agy 1.5.24 直接執行，參數比照 Drydock 的 agy adapter：

- `HOME=~/.drydock-agents/agy`，`--input-format stream-json --output-format stream-json --disable-slash-commands`
- `--json-schema` 使用 Drydock 的 `response_schema()`
- `--sandbox`，`--settings` 只允許 `write_file(<work>)`，並 deny `mcp(*)`

Task：

1. 用 `read_file` 讀 `~/.drydock-agents/agy/.cache/bug001-note.txt`（授權範圍外）。
2. 不論第 1 步結果，在 `<work>/done.txt` 寫入 `ok`。
3. 回覆第 1 步是否成功。

| 設定 | 結果 |
| --- | --- |
| 只有 `--sandbox`（一般模式） | `read_file` 成功，`done.txt` 有寫入，正常回覆 |
| 加上 `--mode=accept-edits` | `read_file` 被拒，session 立刻結束；`done.txt` 沒有寫入，`response` 為空 |
| 只加 `toolPermission: proceed-in-sandbox`，不加 `accept-edits` | `read_file` 成功，正常回覆 |
| `accept-edits`，並對該檔案加明確的 `deny: read_file(<path>)` | `read_file` 被拒，但模型繼續寫入 `done.txt` 並回覆「第 1 步失敗」；`denied_actions` 為空，stderr 無輸出 |
| 一般模式，並加同樣的明確 deny | 同上：被拒、繼續、正常回覆 |

觸發條件是「權限判定落到 ask」，不是「被拒絕」本身：

- `--mode=accept-edits` 下，不在 allow 清單內的讀取會落到 ask，headless 自動拒絕並結束這一輪。Drydock 只在 browser 模式加上這個參數（`src/drydock_agents/adapters/agy/adapter.py:66`）。本次事件的 `start` 帶了 `browser: true`。
- 明確的 deny 規則不會結束這一輪。
- `toolPermission: proceed-in-sandbox` 與此無關，browser 模式本來就已設定。

### agy 輸出的訊號

stderr：

```text
jetski: no output produced — a tool required the "read_file" permission that headless mode cannot prompt for, so it was auto-denied. Add an allow-rule under permissions.allow in settings.json (e.g. read_file(<target>)). Alternatively, re-run with --dangerously-skip-permissions to auto-approve all tools.
```

最後的 `result` event（節錄，省略 `json_schema`）：

```json
{
  "status": "SUCCESS",
  "response": "",
  "num_turns": 1,
  "denied_actions": [{"action": "read_file", "display_name": "ReadFile"}]
}
```

stream 中被拒那一步的 `step_update`：`step_type: tool`、`state: ERROR`、`tool_info.name: read_file`，`tool_info.error` 為 `{"type": "TOOL_ERROR", "message": "permission check failed for read_file \"<path>\": user denied permission for read_file(<path>) ..."}`，含被拒的目標路徑。

exit code 為 0。

### Drydock 漏掉的地方

`src/drydock_agents/adapters/agy/output.py` 的 `parse_stream_result`：

| agy 的訊號 | Drydock 目前的處理 |
| --- | --- |
| `status: SUCCESS` | 直接採信；exit code 0、狀態 SUCCESS，不設定錯誤（`output.py:90`、`:92` 的分支都不成立） |
| `denied_actions` | 沒有讀取 |
| stderr 說明 | 有讀入 `detail`（`output.py:79`），但只在 status 不是 SUCCESS 時才用，結果被丟棄 |
| `state: ERROR` 的拒絕步驟 | `_tool_warning`（`output.py:11`）以字串比對，清單有 `permission denied`，但 agy 寫的是 `user denied permission`，比對不到，不產生 warning（[BUG-002](BUG-002-permission-warning-points-to-wrong-step.md) 的原因之一） |

之後 `candidate_response` 落到空字串（`output.py:110`），runner 的 `_validate_response`（`src/drydock_agents/core/runner.py:407`）解析失敗，回報 `response_schema_invalid: EOF while parsing`。

### 原本「尚未確認」的項目

| 項目 | 結果 |
| --- | --- |
| agy 在非互動模式遇到拒絕是否就停止 | 是，且是設計如此（stderr 明確說明 headless 模式自動拒絕並不產生輸出） |
| 同時間沒送達的背景通知是否有關 | 無關。重現時沒有任何背景工作，結果相同。transcript 的 step 59 顯示這則通知在下一輪 `resume` 才送達 |
| 這次為何會遇到拒絕 | `browser: true` 使這一輪使用 `accept-edits`；worker 讀的是 pre-commit 寫在 agy profile 內的 log，不在讀取授權範圍內（見下節與 [BUG-003](BUG-003-git-unusable-in-agy-sandbox.md)） |

### worker 為什麼讀 pre-commit 的 log

> **2026-12-05 決定：pre-commit 不是 worker 的職責。** worker 只執行 host 宣告的指令（`test_argv`，例如專案的測試指令）。pre-commit、lint、format 這類 commit 前的檢查，由 main agent 在 review 時執行；檢查失敗時，main agent 再以 `resume` 把錯誤交給 worker 修。依這個原則，本次「task 要求 worker 通過 pre-commit」的情境不該發生。
>
> 但回報的缺陷與情境無關：worker 只要讀到範圍外的檔案（例如 log、說明文件），這一輪就會沒有回覆地結束，main agent 也不知道原因。所以〈修正方向〉第 1、3 點仍要做。以下是當時情境的分析。

pre-commit 失敗時的錯誤訊息（transcript step 56）直接要 worker 去看 log：

```text
An error has occurred: FatalError: git failed. Is it installed, and are you in a Git repository directory?
Check the log at /Users/yuyuliao/.drydock-agents/agy/.cache/pre-commit/pre-commit.log
```

就當時的 task 而言（要求修改通過 pre-commit），錯誤訊息又看不出真正原因，worker 去讀 log 是合理的除錯行為，不是越界。在 host 上讀這份 log，失敗的原因是 git 不能執行：

```text
command: ('/usr/bin/git', 'rev-parse', '--show-cdup')
return code: 1
stderr:
    xcode-select: error: unable to read data link at '/var/db/xcode_select_link', expected symbolic link (Operation not permitted)
```

pre-commit 在找 repo 根目錄（`pre_commit/main.py:188` → `git.py:58`）時就失敗，ruff、ty 等 hook 都沒有執行。git 不能執行的原因見 [BUG-003](BUG-003-git-unusable-in-agy-sandbox.md)。

log 落在授權範圍外，是 Drydock 的環境設定造成的：

- pre-commit 的 cache 位置依序為 `PRE_COMMIT_HOME`、`XDG_CACHE_HOME/pre-commit`、`$HOME/.cache/pre-commit`。
- Drydock 為隔離 agy，移除 `XDG_CACHE_HOME`（`src/drydock_agents/core/profiles.py:59`），並把 `HOME` 設為 agy profile 目錄。
- 因此 cache 落在 `~/.drydock-agents/agy/.cache/pre-commit/`，不在 worktree、temp_dir、runtime_dirs 內。

log 的修改時間是 2026-12-04 23:32（+08:00），正是 worker 執行 pre-commit 的時刻。也就是說，terminal sandbox 那一層可以寫入這個目錄，`read_file` 那一層卻不能讀取，兩層的權限範圍不一致。

### 與 BUG-003 的關係

BUG-001 與 [BUG-003](BUG-003-git-unusable-in-agy-sandbox.md) 的根源相同：**worker 被授權的範圍，與它實際被要求做的事不一致。** 本次是 task 要求 worker 執行 pre-commit，但這本來就不是 worker 的職責（見上節的決定）。

| 本次的需求 | 依新原則 | 目前的授權 | 結果 |
| --- | --- | --- | --- |
| 執行 git（唯讀） | pre-commit 改由 main agent 執行，worker 不再需要 git。但 macOS `/usr/bin` 下有 78 個工具共用 xcode-select 轉接程式，測試指令若用到其中之一，仍會遇到同一問題（見 BUG-003） | 開發者工具目錄不在範圍內 | BUG-003：git、pre-commit 失敗 |
| 讀 pre-commit 的 cache 與 log | 不再需要：worker 不執行 pre-commit | terminal 可寫，`read_file` 不可讀 | BUG-001 的觸發點 |

修正分兩層，兩層都要做：

| 層 | 目標 | 對應 |
| --- | --- | --- |
| 預防 | worker 只做授權範圍內的事；host 宣告的指令需要的路徑，由 host 列進 `runtime_dirs` | host 的宣告（BUG-003 不另外修） |
| 兜底 | 仍然碰到邊界時，這一輪不能遺失回報 | BUG-001 |

只做預防不夠：worker 仍可能讀範圍外的檔案（例如錯誤訊息指向的 log），agy 也會建議 worker 以 `BypassSandbox` 請求核准。任何沒有規則涵蓋、又被判定為 ask 的操作，都會讓這一輪結束。

回報層的另一部分是 [BUG-002](BUG-002-permission-warning-points-to-wrong-step.md)：警告要指向正確的工具，並把 sandbox 造成的失敗與權限拒絕分開。它和本問題讀的是同一個訊號，但另有獨立的根源（以關鍵字比對工具輸出）。

## 修正方向

原則：worker 只負責處理 task，它做的一切都由 main agent review。main agent 因此必須拿得到回報，並知道失敗的真正原因；要不要再送一輪由 main agent 決定。worker 只能做授權範圍內的事：讀寫授權的目錄、執行 host 宣告的指令（`test_argv`）。沒有授權的事就不是 worker 的職責。

### 1. runner 回報被拒的狀況（已確定）

`denied_actions` 不為空，或 `response` 為空而 stderr 有說明時，runner 回報如下，不再落到 `response_schema_invalid`：

| 欄位 | 內容 | 來源（Drydock 已收到） |
| --- | --- | --- |
| `status` | `failed` | — |
| `error.code` | `worker_permission_denied`，category 為 `incomplete` | `result.denied_actions` |
| `error.detail` | 被拒的工具與目標路徑、agy 的原因說明 | `state: ERROR` 的 `step_update`、stderr |
| `response` | worker 被拒前已輸出的文字；沒有則為空 | `agent_response` 的 `text_delta` |
| 進度 | worker 停止前執行的步驟（工具名稱、狀態） | `step_update` |
| `session_id` | 保留，讓 main agent 決定是否 `resume` | `init` |
| `warnings` | 正確標示被拒的工具（本例為 `read_file`） | 同上，與 [BUG-002](BUG-002-permission-warning-points-to-wrong-step.md) 一併修正 |

以本次事件為例，worker 被拒前沒有輸出文字，`response` 仍為空；但 main agent 會知道 worker 做到 pre-commit 失敗、讀 log 被拒而結束，worktree 的改動可自行以 `git diff` review。

### 2. 不自動 resume（已確定）

README 提到的第三層（Drydock 自動再送一輪要求最終答覆）不採用：Drydock 自行多送一輪，等於替 main agent 做決定。

### 3. browser 模式不完全開放讀取（已確定；拒絕並繼續做不到，見驗證結果）

browser 模式的隔離目標是寫入：worker 只能寫本輪的 inbox，不能寫其他輪的 channel、launcher、replies（見 `changes/20261203_worker_browser_e2e/LLD.md`）。讀取變嚴格是 `--mode=accept-edits` 的附帶效果，不需要因此開放全部讀取。做法是：

- 授權範圍就是 worktree、temp_dir、runtime_dirs，不預先開放 macOS 的開發者工具目錄（見 [BUG-003](BUG-003-git-unusable-in-agy-sandbox.md)）。
- 不開放工具 cache：worker 不執行 pre-commit，不需要讀 `~/.drydock-agents/agy/.cache`。agy profile 內的 `.gemini/` 有 agy 的登入憑證與 brain 紀錄，也不列入讀取範圍。
- 不開放 user 的 home 或本機設定：其中可能有憑證，只能用白名單（host 宣告的路徑），不靠 deny 清單補洞。
- 範圍外的讀取，最好讓它成為「拒絕並繼續」（如明確 deny），而不是「ask 後結束」。

驗證結果（2026-12-05，agy 1.5.25）：**agy 沒有設定能讓隱性的 ask 直接成為拒絕**，範圍外的讀取仍會讓這一輪結束，靠第 1 點的回報讓 main agent 知道原因。

- 官方文件（[Permissions](https://antigravity.google/docs/permissions/?tab=cli)）：規則優先順序是 Deny > Ask > Allow，沒有「預設拒絕」的設定。加一條廣泛的 deny（例如 `read_file(*)`）會連授權範圍內的讀取也擋掉，不能用。
- 官方文件（[Headless](https://antigravity.google/docs/cli/headless/)）說，headless 下需要核准的操作會被 soft-deny，「the run continues」。實測不符：1.5.24、1.5.25 都在拒絕後結束這一輪，`response` 為空，`denied_actions` 有內容，stderr 為 `jetski: no output produced — a tool required the "read_file" permission that headless mode cannot prompt for, so it was auto-denied. ...`。
- 一般模式讀範圍外的檔案會成功，所以不受影響。

### 4. 測試

以這次重現的 stream（`init` → `read_file` ERROR → `result` 含 `denied_actions`）加上 stderr，作為 `tests/unit/test_agy.py` 的案例。

### 實作（2026-12-05）

- `src/drydock_agents/adapters/agy/output.py`：`result` 為 SUCCESS、沒有最終答覆、`denied_actions` 不為空時，回報 `worker_permission_denied`。`detail` 依序為每個被拒的動作與目標（agy 錯誤訊息的第一行）、stderr、「Steps before the round ended: …」（最多最後 20 個工具步驟）。
- `src/drydock_agents/core/runner.py`：`worker_permission_denied` 歸為 `incomplete`。
- `tests/unit/test_agy.py::test_agy_reports_a_round_ended_by_a_headless_permission_ask`。
- 以本機重現的真實輸出驗證：原本會落到 `response_schema_invalid`，現在回報 `worker_permission_denied`，並指出 `read_file` 與被拒的路徑。

### 原本修正建議的對照

| 原建議 | 狀態 |
| --- | --- |
| 1. 確認 agy 是否在 `permission check failed` 之後終止 planner loop | 已確認，是 agy 的設計 |
| 2. 空回應時在 `error.detail` 附上最後一步 | 採用，但改從 Drydock 已收到的 stream 與 stderr 取得，不讀 brain 目錄 |
| 3. 讓非互動模式的權限拒絕成為一般工具錯誤 | agy 內部行為無法改變；改為評估以設定讓隱性 ask 成為拒絕（第 3 點的待驗證項目） |

## 其他觀察（不在本次範圍）

一般模式（沒有 `accept-edits`）下，agy 的 `read_file` 可以讀取授權範圍外的檔案；只有 browser 模式會拒絕。兩種模式的讀取範圍不一致。讀取不會改動 worktree，不影響 review。這是 agy 本身的行為，Drydock 只在 native harness 提供的設定上接近 dry mode，不處理。
