# Fix：Codex worker 派工問題

狀態：**實作完成，review 通過。** 分類與處理範圍已由 user 於 2026-12-08 定案。agy agent 於 2026-12-08 實作 TASK-001 至 TASK-003；完整測試 512 個通過、28 個略過，pre-commit 通過。

## 文件

| 文件 | 內容 |
| --- | --- |
| README.md（本文件） | 問題來源、分類、定案、對外行為變更、驗收條件、流程、各項依據 |
| [SYSTEM_DESIGN.md](SYSTEM_DESIGN.md) | Codex 指令警告的判斷方式、Drydock 看得到與看不到的事、文件修改的原則 |
| [LLD.md](LLD.md) | 確切的程式、測試與文件文字 |
| [TASK-001](TASK-001-codex-command-warnings.md) | Codex 指令警告：測試資料、程式、單元測試 |
| [TASK-002](TASK-002-skill-and-docs.md) | Skill 與長期文件的文字 |
| [TASK-003](TASK-003-mock-test-data.md) | 測試資料改用 mock，移除擷取的原始輸出 |

## 來源

2026-12-07 至 2026-12-08，在另一個專案用 `dry-worker` MCP 的 `start`／`resume` 派工給 Codex worker，共 4 個 session、12 輪。派工的 main agent 把過程中遇到的 11 個問題寫成紀錄（放在 `temp/` 下，不進版控）。

| 項目 | 值 |
| --- | --- |
| Host | Claude Code 2.1.337，經 MCP 呼叫 `dry-worker` |
| Backend | codex 0.174.0，effort `medium` |
| Drydock | 0.5.1（`main` 的 `db2797c`） |
| 授權 | `workspace_access`：checkout、一個暫存目錄、一個 Python runtime 目錄、每輪一個測試指令；沒有開 `web` 與 `browser` |
| 專用 profile | `~/.drydock-agents/codex/` 沒有 `config.toml`，原生基準是唯讀沙箱、沒有網路 |

2026-12-08 的核對用了四種資料：

- 呼叫端的對話紀錄：每輪的派工內容與 MCP 結果。
- 四份 Codex rollout。
- Drydock 原始碼。
- 實測：以 `codex sandbox` 重現沙箱限制；實際派 4 輪 Codex worker，其中 3 輪擷取 `codex exec --json` 的 stdout。

## 分類方式

依「要改哪裡才能解決」分類：

| 類別 | 意思 | 處理方式 |
| --- | --- | --- |
| **程式** | Drydock 自己的程式：解析 Codex 的輸出、組出結果 | 在這個 branch 修 |
| **原生 worker** | Codex CLI 本身的行為（沙箱、核准機制、事件輸出、用量統計）。Drydock 只能用 Codex 提供的設定，改不了它的行為 | 不修；在文件寫一句說明（2026-12-05 的定案） |
| **Skill 文件** | `dry-worker` skill 與它的 reference 告訴 main agent 怎麼派工、怎麼看結果的文字 | 在這個 branch 改文字 |
| **呼叫端** | main agent 這次的派工內容有誤，和 Drydock 的程式、文件都無關 | 不處理 |
| **不是問題** | 流程照設計運作 | 不處理 |

一個問題可以同時屬於兩類。例如沙箱擋住測試是原生行為，但 Drydock 把它回報成錯的警告是程式的問題。

## 原紀錄 11 個問題的去向

| 編號 | 原紀錄的問題 | 去向 |
| --- | --- | --- |
| 1 | 結果裡沒有測試的執行證據 | S-1（文件寫了結果裡沒有的東西）。結果不附指令紀錄，見[定案 1](#定案) |
| 2 | worker 沒發現整合測試會失敗 | S-4（資訊對齊） |
| 3 | worker 為一行斷言停下，整輪沒有產出 | 不是問題：這是預期的流程，見[定案 3](#定案)。S-4 新增的定義說明這個流程，不另加條文 |
| 4 | 沙箱不允許繫結本機 socket | W-1（限制本身）、W-3（擴權被拒）、C-1（回報成錯的警告）、C-2（被拒的擴權沒有回報） |
| 5 | `warnings[].detail` 夾帶整段 pytest 輸出 | C-1 |
| 6 | worker 無法執行瀏覽器驗收 | 呼叫端：Drydock 已有 `browser: true`，這次沒有向 user 取得授權，main agent 也沒有在前一個任務自己跑 |
| 7 | 程式沒有經過專案的格式化工具 | S-3 |
| 8 | 無法執行型別檢查，漏掉一個呼叫者 | S-3（型別檢查不在 worker 範圍內）；測試範圍太窄的部分是 S-4；期望的功能見[不修的項目](#不修的項目) |
| 9 | 給 worker 的說明有錯 | 呼叫端 |
| 10 | 測試範圍擴大後沙箱失敗變多 | W-1、W-2、C-1；`/tmp` 與排除清單見[不修的項目](#不修的項目) |
| 11 | `detail` 隨失敗數量放大 | C-1 |

## 總表

### 程式

| 項目 | 原編號 | 問題 | 位置 |
| --- | --- | --- | --- |
| C-1 | 4、5、10、11 | 指令因沙箱失敗時，Drydock 回報成「權限被拒」，而且 `detail` 是整段指令輸出 | `src/drydock_agents/adapters/codex/output.py:108-120` |
| C-2 | 4 | worker 請求擴權被拒，結果裡沒有任何警告。實測確認 Codex 的 stdout 有這個指令的事件，Drydock 沒有處理 | 同上 |

### 原生 worker

| 項目 | 原編號 | 行為 | 處理 |
| --- | --- | --- | --- |
| W-1 | 4、10 | 網路關閉時，Codex 的沙箱擋掉所有 socket，包含 loopback 與 Unix socket | 文件說明 |
| W-2 | 10 | macOS 沙箱擋住 Chromium 啟動所需的 Mach port | 文件說明，併入 W-1 |
| W-3 | 4 | headless 的 `codex exec` 沒有人可以核准，擴權請求一律被拒 | 由 C-2 回報 |
| W-4 | 觀察 | Codex 不會把可執行的指令限制在 `test_argv`（12-05 已記錄） | 文件說明 |
| W-5 | 新 | `resume` 時 Codex 回報的 `usage` 是整個 session 的累計值 | 文件說明 |
| W-6 | 新 | 很快就因沙箱失敗的指令，Codex 完全不輸出事件；Drydock 看不到，也就無法回報 | 文件說明 |

### Skill 文件

| 項目 | 原編號 | 問題 | 要改的內容 |
| --- | --- | --- | --- |
| S-1 | 1 | 文件要 main agent 去看「worker 的工具輸出」，但結果裡沒有這項資料 | 六處文字改成和實際的結果一致：變動看 diff，測試結果是 worker 的說法 |
| S-2 | 5、10 | 兩份 reference 讀結果的段落沒有提到 `warnings` 與 `usage` | 各補一行 |
| S-3 | 7、8、10 | main agent 期望 worker 執行它範圍外的檢查（格式化、型別檢查、需要沙箱外環境的測試） | 由 S-4 新增的定義涵蓋：沒有列在「worker 可以執行什麼」裡的事由 main agent 負責。不另加條文，不列出特定工具 |
| S-4 | 2、8 | main agent 沒有把它要的東西寫清楚，卻期望 worker 做到。例如驗收要跑整合測試，授權與要求卻只寫了單元測試 | 在 `SKILL.md` 新增一節定義 worker：負責什麼（request 寫的任務）、可以執行什麼（私有 workspace 與這一輪授權的事）、可以給予什麼（答覆、列出的檔案、checkout 的變動）。沒列的就不是 worker 的。不逐案加條文，見[定案 5](#定案) |

### 呼叫端

| 原編號 | 問題 | 說明 |
| --- | --- | --- |
| 6 | worker 無法執行瀏覽器驗收 | `browser: true` 是既有功能（`SKILL.md:56`），條件是 user 授權。這次沒有詢問，前一個任務的瀏覽器驗收 main agent 也沒有自己跑 |
| 9 | main agent 告訴 worker「型別檢查的警告不擋 commit」，實際上會擋 | 把沒確認過的事當成事實轉述，和 Drydock 無關 |

## 不修的項目

原紀錄提出、但不採納的期望：

| 期望 | 不修的理由 |
| --- | --- |
| `workspace_access` 能宣告 `/tmp` 下的暫存目錄（問題 10） | Drydock 的設定是刻意的：原生基準為唯讀時，`/tmp` 維持唯讀，暫存走 `temp_dir` 並設定 `TMPDIR`（`adapters/codex/workspace_access.py:174-191`、`core/runner.py:220-225`）。這次失敗的測試把路徑寫死在 `/tmp`，沒有使用 `TMPDIR`。worker 只寫授權的目錄 |
| 授權多個指令，或在沙箱內執行 pre-commit 的單一 hook（問題 8） | 2026-12-05 定案：lint、format、pre-commit 由 main agent 在 review 時執行，不為此擴充介面 |
| 讓 worker 執行的指令能使用 loopback（問題 4、10） | 沒有找到只開 loopback 的原生設定，能做的只有打開整個網路。user 決定不開放，見[定案 4](#定案) |
| 提供「已知會因沙箱失敗的測試」的排除清單（問題 10） | `test_argv` 是與測試框架無關的指令，Drydock 不介入 `pytest --ignore` 這類語法。沙箱內跑不了的測試由 main agent 在 worker 外執行，或由 main agent 自己組出沙箱內跑得完的測試指令 |

## 定案

user 於 2026-12-08 的決定：

1. **結果不附 worker 執行過的指令**（問題 1）。worker 做的是非 coding 的任務時，內容直接在答覆裡；做 coding 任務時，變動用 `git diff` 看。列出所有執行過的指令沒有意義。這個 branch 只做 S-1。
2. **問題 2 是資訊對齊的問題。** main agent 有沒有把它要的資訊明確寫給 worker 是關鍵；沒說清楚卻期望 worker 執行，責任在 main agent。寫進 skill，即 S-4。
3. **問題 3 不是問題，是好的案例。** worker 會自己判斷任務與程式碼現況怎麼處理；它認為有問題就回報給 main agent，由 main agent 判斷，了解後再用 `resume` 送出下一輪。多出的那一輪不算浪費。
4. **不開放 worker 指令的網路。** `web` 的意思維持「給 worker 上網查資料的工具」，不連帶打開沙箱的網路。需要 socket 的測試由 main agent 在 worker 外執行（S-3）。
5. **Skill 定義 worker，不逐案加規則。** Skill 是 guideline：它明確定義 worker 負責什麼、可以執行什麼、可以給予什麼，main agent 才能理解怎麼使用 dry-worker，遇到新的情況能自己推出該怎麼做。每遇到一個案例就加一條規則，條文會一直增加，沒寫到的情況 main agent 還是不會處理。之後遇到新案例時這樣判斷：

   | 情況 | 做法 |
   | --- | --- |
   | Skill 寫的事實是錯的，或漏了一項事實（例如結果裡有什麼、沒有什麼） | 修正事實。這次的 S-1、S-2 |
   | main agent 該怎麼做可以從 worker 的定義推出來 | 不改 skill。這次的問題 3、6、9 |
   | 定義解釋不了這個案例 | 定義有缺，修定義。這次的 S-3、S-4：skill 原本沒有完整定義 worker |
6. **Drydock 不自己記錄用量。** 各家 harness 回報的數字最準確，用量以它們為準；Drydock 不保存自己的用量紀錄。這個 branch 只在文件說明 Codex 在 `resume` 時回報累計值（W-5）。結果結構的分組與各 adapter 的 usage 處理另見 [`20261208_result_structure_and_usage`](../20261208_result_structure_and_usage/README.md)。
7. **測試資料用 mock，不保留 evidence。** 專案是公開的：擷取的原始輸出與探測腳本不進版控，codebase 以外的地方不留程式碼。測試改用依實測形狀寫成的事件（TASK-003）。先前 change 的 `evidence/` 一併移除，既有文件裡的本機路徑與其他專案的名稱也一併清除。實測的結果以文字與表格記錄在本文件。

## 對外行為變更

只影響 Codex backend 的 `warnings`。錯誤（`error`）、答覆、`status` 都不變。

| # | 情況 | 之前 | 之後 |
| --- | --- | --- | --- |
| 1 | 指令結束碼非 0，輸出含 `operation not permitted`、`permission denied` 或 `sandbox denied` | `tool_permission_denied`，`detail` 是整段輸出 | `sandbox_error`，`detail` 第一行是指令，之後最多 5 行含上述字樣的輸出（去除重複，每行最多 300 字元） |
| 2 | 同一輪中，同一個指令以相同的方式失敗多次 | 每次一筆警告 | 內容完全相同的警告只保留一筆 |
| 3 | 指令的狀態是 `failed`，沒有結束碼，也沒有輸出（擴權請求被拒） | 沒有警告 | `tool_permission_denied`，`detail` 第一行是指令，第二行說明 Codex 沒有啟動它 |
| 4 | `item.updated` 事件中的指令 | 符合 #1 的條件就產生警告 | 忽略；只看 `item.completed` |

#1 會改變 Codex 警告的代碼，依賴 `tool_permission_denied` 判斷 Codex 路徑被拒的 host 會受影響。版本號由 user 在合併前決定。

## 驗收條件

- [ ] 依實測形狀寫成的兩組事件分類如下：沙箱失敗、找不到指令、工作目錄不存在這一組產生一筆 `sandbox_error`；沙箱失敗後擴權被拒這一組產生一筆 `sandbox_error` 與一筆 `tool_permission_denied`。
- [ ] repo 裡沒有擷取的原始輸出與探測腳本：這個 change 與先前 change 的 `evidence/` 都不存在。
- [ ] 上表 #1～#4 都有單元測試。
- [ ] Codex 的沙箱警告 `detail` 最多 6 行，每行最多 300 字元。
- [ ] `plugins/drydock-agents/skills/dry-worker/` 下不再有要 main agent 查看「worker 的工具輸出／工具結果」的文字。
- [ ] 除 [LLD §4](LLD.md#4-testsunittest_codexpy) 指定的改寫外，既有測試不修改即全部通過（`uv run pytest tests`）。
- [ ] `uv run pre-commit run --files <變更的檔案>` 通過（由 reviewer 執行）。

## 流程

1. Development pane 的 agy agent 依 TASK 的順序實作，每個 TASK 完成後回報變更檔案清單與測試結果，不 commit。
2. Claude review：比對 LLD、執行完整測試與 pre-commit。有問題就退回；若問題出在文件，先修文件並記錄在對齊紀錄。
3. review 通過後由 Claude commit。

LLD 有錯或和程式碼現況不符時，實作者停下來回報確切位置，不要自行猜測。

## 各項依據

### C-1：沙箱失敗被回報成「權限被拒」，`detail` 是整段輸出

`output.py:108-120` 的規則：`command_execution` 的 `exit_code` 非 0，且 `aggregated_output` 含 `operation not permitted`、`permission denied`、`sandbox denied` 任一字樣，就產生一筆 `tool_permission_denied`，`detail` 是整段 `aggregated_output`。

12 輪的結果：

| 輪次 | 警告筆數 | 最大的 `detail` | 內容 |
| --- | ---: | ---: | --- |
| 2-2 | 2 | 9,268 字元、159 行 | pytest 輸出；3 個失敗中有 2 個與沙箱無關，worker 後來已修好 |
| 2-3、3-2、3-3 | 各 2 | 約 1,100～1,200 字元 | 同一個測試（繫結 `127.0.0.1` 失敗） |
| 3-1 | 4 | 6,679 字元、112 行 | 5 個失敗，4 個與沙箱無關 |
| 3-4、4-1 | 各 1 | 1,088、2,064 字元 | 同一個測試 |
| 4-2、4-3 | 各 1 | 38,325 字元、704 行 | 16 個沙箱造成的失敗；佔整個結果的 84% |

16 筆警告都是 pytest 的失敗輸出，觸發字樣是追蹤裡的 `PermissionError: [Errno 1] Operation not permitted`。每一筆對應一次失敗的 pytest 執行。

問題：

1. **錯誤碼不對。** 這些是沙箱造成的指令失敗，不是 harness 拒絕工具呼叫。Drydock 已有 `sandbox_error`（`core/errors.py:378` 的 `sandbox_failure_warning`），`reference/cli.md:78` 也已說明它的意思。
2. **`detail` 沒有上限，也沒有指令本身。** 目前只放 `aggregated_output`。
3. **內容誤導。** `detail` 夾帶與沙箱無關、且 worker 已修好的失敗，讀的人會當成最終狀態。

把新的規則套用到這 16 筆的原始輸出：14 筆變成 94 字元、2 行；4-2 與 4-3 的兩筆變成 466 字元、6 行。

既有測試 `tests/unit/test_codex.py::test_codex_uses_path_from_native_command_execution_denial` 斷言的是現在的行為，而且它用的事件（`touch` 到範圍外的路徑，結束碼 1）Codex 0.174.0 實際上不會輸出（見 W-6）。修正時改寫。

### C-2：擴權被拒沒有警告

四個 session 只有一次擴權請求（2-2 輪）：worker 以 `sandbox_permissions: "require_escalated"` 要求重跑測試指令，1 毫秒後得到 `exec_command failed: CreateProcess { message: "Rejected(\"approval request failed\")" }`。這一輪結果的 2 筆警告都不含 `approval request failed`，兩筆都是 C-1 的 pytest 輸出。原紀錄的問題 4 把這兩筆警告當成擴權被拒的結果，這是誤解。

2026-12-08 以 Codex 0.174.0 重現。被拒的指令在 stdout 的事件是：

```json
{"type": "item.completed", "item": {"id": "item_2", "type": "command_execution", "command": "/bin/zsh -lc 'python3 slow.py'", "aggregated_output": "", "exit_code": null, "status": "failed"}}
```

事件裡沒有被拒的原因，只能從形狀辨認：`status` 是 `failed`、`exit_code` 是 `null`、`aggregated_output` 是空字串。`output.py:108` 以 `item.get("exit_code")` 為條件，`null` 不成立，所以沒有警告。

同一天另一輪實測中，其他失敗的指令形狀不同：

| 情況 | `status` | `exit_code` | `aggregated_output` |
| --- | --- | --- | --- |
| 擴權請求被拒 | `failed` | `null` | 空字串 |
| 執行 3 秒後因沙箱失敗 | `failed` | `1` | 完整輸出 |
| 找不到指令 | `failed` | `127` | `zsh:1: command not found: …` |
| 工作目錄不存在 | `failed` | `-1` | `Failed to create unified exec process: …` |
| 成功 | `completed` | `0` | 輸出 |

### W-1、W-2：沙箱的限制

以 `codex sandbox` 套用和 Drydock 相同的 profile 設定（`extends=":workspace"`、`workspace_roots`、`:tmpdir` 與 `:slash_tmp` 為 `read`），執行一個探測腳本：

| 設定 | 繫結 loopback | Unix socket（在 `TMPDIR` 內） | 在 `/tmp` 建目錄 | 對外連線 |
| --- | --- | --- | --- | --- |
| `network.enabled=false`（Drydock 目前的結果） | 拒絕 | 拒絕 | 拒絕 | 拒絕 |
| 加上 `network.allow_local_binding=true` | 拒絕 | 拒絕 | 拒絕 | 拒絕 |
| `network.enabled=true` | 允許 | 允許 | 拒絕 | 允許 |

Drydock 把 `network.enabled` 設成原生基準的值（`adapters/codex/workspace_access.py:171`）。沒有找到只開 loopback 的設定。`codex sandbox` 不會啟動 Codex 的網路代理，所以「以網域清單限制對外連線」的組合沒有驗證。

4-2、4-3 輪各有 12 個設定錯誤與 4 個失敗。12 個設定錯誤都是測試在 `/tmp` 建目錄被拒；4 個失敗中包含繫結 socket 與啟動 Chromium 被拒的案例。

`web` 與沙箱的網路是兩層，互不相干：

| | 誰執行 | 受沙箱限制 | 由什麼控制 |
| --- | --- | --- | --- |
| web search | Codex 自己（rollout 記錄為 `web.search` extension，不是 worker 執行的指令） | 否 | `web`：Drydock 把 `web_search` 設為 `live`（`adapters/codex/plugins/web.py`） |
| worker 執行的指令（測試、`curl`） | 沙箱內的子程序 | 是 | 專用 profile 的原生基準，不受 `web` 影響 |

實測（`dry-worker start --backend codex --web`）：用 web search 查 PEP 20 成功；同一輪執行 `curl https://example.com` 失敗（`Could not resolve host`，結束碼 6）；這一輪的沙箱是唯讀、網路為 `restricted`。

### W-4：Codex 不限制指令

`adapters/codex/workspace_access.py` 沒有讀取 `test_argv` 與 `runtime_dirs`，結果只回報 `test_argv_requested: true`（`core/runner.py:231`）。rollout 顯示 worker 每輪執行 3 到 74 個指令，包含 `git diff`、`rg`、以 `python -c` 改寫檔案。

這是 Codex 的行為，不是三個 backend 共通的：Claude adapter 會把 Bash 限制在 `cd <worktree>` 與 `test_argv` 這一個指令（`adapters/claude/workspace_access.py:42-50`）。

### W-5：`usage` 是累計值

三個 adapter 都是原樣轉交原生的 `usage`（Codex 在 `output.py:57-60`）。對照 rollout 的 `token_usage_record`：

| 輪次 | 耗時 | 結果的 `usage.input_tokens` | rollout 這一輪 | rollout 整個 session 累計 |
| --- | ---: | ---: | ---: | ---: |
| 2-1（start） | 44 秒 | 160,289 | 160,289 | 160,289 |
| 2-2（resume） | 901 秒 | 8,732,483 | 8,572,194 | 8,732,483 |
| 2-3（resume） | 352 秒 | 12,316,486 | 3,584,003 | 12,316,486 |
| 2-4（resume） | 33 秒 | 13,310,148 | 993,662 | 13,310,148 |

另外兩個 session 的 `resume` 也一樣。Drydock 的 runner 不保存前一輪的結果，沒有基準可以算出單輪用量。

### W-6：很快就失敗的指令沒有事件

2026-12-08 的實測要 worker 依序執行六個指令，worker 的答覆列出六個結果，但 stdout 只有三個 `command_execution`：

| 指令 | worker 看到的結果 | stdout 的事件 |
| --- | --- | --- |
| `python3 probe.py`（立刻繫結 socket） | 結束碼 1，`PermissionError` | 沒有 |
| `python3 slow.py`（3 秒後繫結 socket） | 結束碼 1，`PermissionError` | 有 |
| `touch /private/tmp/drydock-outside.probe` | 結束碼 1，`Operation not permitted` | 沒有 |
| `drydock-no-such-binary --version` | 結束碼 127 | 有 |
| 在不存在的目錄執行 `ls` | 沒有結束碼 | 有（`exit_code` 是 `-1`） |
| `python3 probe.py`（再一次） | 結束碼 1，`PermissionError` | 沒有 |

三個沒有事件的指令在 rollout 裡也沒有 `CommandExecution` 項目。原因沒有查明；可觀察到的差別是它們都在不到 1 秒內因沙箱而失敗。原紀錄的 12 輪中，產生警告的都是執行較久的 pytest。

### S-1：文件提到結果裡沒有的資料

以下六處要 main agent 去看 worker 的工具輸出或工具結果，但 MCP 與 CLI 的結果都不含這項資料：

| 位置 | 內容 |
| --- | --- |
| `SKILL.md:68` | 測試要有工具輸出或測試產物作為證據，否則標為未驗證 |
| `reference/mcp.md:65`、`reference/cli.md:66` | 實際生效的權限要看 worker 的原生工具結果 |
| `reference/mcp.md:66`、`reference/cli.md:67` | 測試的結束碼取自 worker 的工具輸出或測試產物 |
| `reference/mcp.md:81`、`reference/cli.md:89` | 是否真的執行了網頁擷取或搜尋，要看 worker 的工具結果 |

原紀錄 12 輪的 `structured_response.artifacts` 中，11 輪是空陣列，2-2 輪有 2 個檔案（worker 產出的比對檔，不是測試證據）。

### S-2、S-3、S-4 與其他項目

以下都以呼叫端紀錄中實際送出的派工內容核對過。

| 項目 | 依據 |
| --- | --- |
| S-2 | `reference/mcp.md:59-67` 列出答案、binding、權限、結束碼、錯誤，沒有 `warnings` 與 `usage`。`sandbox_error` 的解讀已寫在 `cli.md:78` 與警告本身的 `remedy`。4-2、4-3 輪 main agent 自己想出「要 worker 列出失敗的測試名稱」的做法 |
| S-3 | 2-2 輪 worker 找過格式化工具（`ls .venv/bin/ruff`、`command -v ruff`），專案環境裡沒有。4-1 輪起 main agent 把這些限制寫進 context，之後 commit 一次通過。`SKILL.md:49` 已有「只要求授權範圍內的工作」 |
| S-4（問題 2、8） | 第 1 輪的測試指令只涵蓋一個模組的單元測試，requirements 還寫「不要執行全量測試；只執行指定的」那個目錄，而任務文件的驗收指令包含同一個模組的整合測試。3-1 輪改了函式簽章，測試指令只涵蓋被修改的模組，沒有涵蓋另一個模組的呼叫者 |
| 問題 3（不是問題） | 2-1 輪的 requirements 同時有「只修改…列出的…」與「LLD 與程式碼現況衝突、或需求不明確時，停下來回報」。worker 發現一個必須跟著改的測試檔不在清單內，44 秒後停下回報；main agent 判斷後放寬範圍，用 `resume` 送出下一輪 |
| 問題 9 | 3-3 輪的派工寫「另外有一個不擋 commit 的警告，不需要處理」；3-4 輪更正，多花一輪 |

## 與 agy 的討論

2026-12-08 請 Development pane 的 agy agent 以 reviewer 身分讀分類的第一版、原紀錄、Codex 與 agy 的 adapter、skill 文件。它提出的事實都對照程式碼確認過。

採納的意見：

| agy 的意見 | 修改 |
| --- | --- |
| `usage` 累計是 Codex 的原生行為，三個 adapter 都原樣轉交，runner 也沒有前一輪的資料可以算差值，不該列為要修的程式 | 從程式移到原生 worker（W-5），處理方式改為文件說明 |
| 擴權被拒那一項還沒確認 stdout 有沒有事件，放在程式太早 | 先標為待驗證；實測確認有事件後列為程式（C-2） |
| 「結果附上指令紀錄」是跨三個 backend 的新功能，不是這個 branch 的 bug；要立刻修的是文件 | 拆成 S-1（文件）與「要不要做這個功能」；後者 user 決定不做 |
| 轉述沒確認過的事實和 Drydock 無關，不屬於 skill | 問題 9 改歸呼叫端 |
| 瀏覽器驗收是既有功能，不該和格式化、型別檢查並列成「worker 範圍外」 | 問題 6 改歸呼叫端 |
| `sandbox_error` 的解讀文件已經有了，缺的只是 reference 沒有提到 `warnings` | S-2 縮小成補一行 |
| C-1 不能直接比照 agy：agy 認的是原生標記，Codex 沒有；另外 `item.updated` 沒有過濾、`detail` 沒有指令 | 寫進 [SYSTEM_DESIGN.md](SYSTEM_DESIGN.md) 的判斷規則 |
| 「不修多個指令」的理由不能用「Codex 本來就不限制指令」，因為 Claude adapter 會限制 | 理由只保留 12-05 的定案；W-4 補上 Claude 的行為 |
| 排除清單的理由寫成「屬於 S-1」不對；`/tmp` 的失敗漏了「測試把路徑寫死」這一層 | 兩項的理由都改寫 |
| 過時的敘述不只兩處 | S-1 列出六處 |

意見不同、由 user 定案的地方：

- **問題 2（測試範圍）要不要寫進 skill。** agy 認為是派工的一般常識，不寫；Claude 認為可以併進 S-3。user 的決定：它屬於資訊對齊，寫進 skill（S-4）。
- **問題 3（worker 停下來回報）。** agy 和 Claude 都把它當成派工內容的失誤；user 指出這是預期的流程，不是問題。
