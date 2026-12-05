# BUG-003：agy sandbox 內不能執行 git

## 摘要

macOS 上 `/usr/bin/git` 是 Command Line Tools 的 shim，執行時要讀 `/var/db/xcode_select_link`。agy worker 的 sandbox 拒絕這個讀取，所以 worker 內任何呼叫 git 的指令都失敗：

```text
xcode-select: error: unable to read data link at '/var/db/xcode_select_link', expected symbolic link (Operation not permitted)
xcode-select: error: No developer tools were found and no install could be requested (possibly because there is no active GUI session).
```

連帶影響：

1. **pre-commit 不能執行**：`pre-commit run --files ...` 一開始就呼叫 `git rev-parse` 找 repo 根目錄，失敗為 `FatalError: git failed. Is it installed, and are you in a Git repository directory?`。trading repo 要求每次修改都通過 pre-commit（含 `ruff`、`ty`），worker 因此無法完成 TASK 的驗收項目。
2. **依賴 git 的測試失敗**：`tests/unit/release/test_metadata.py::test_release_tag_uses_pyproject_version`（4 個參數）在 sandbox 內失敗，在 host 上通過。
3. **pre-commit log 寫到 worker 不能讀的地方**：pre-commit 的 cache 目錄被設在 `~/.drydock-agents/agy/.cache/pre-commit/`，錯誤訊息要 worker 去看 `pre-commit.log`。但這個目錄不在 worktree、temp_dir 或 runtime_dirs 內，worker 讀取時被拒，接著觸發 [BUG-001](BUG-001-agy-ends-without-answer-after-permission-denial.md)。

Host 上 `/var/db/xcode_select_link` 是正常的 symlink（`-> /Library/Developer/CommandLineTools`），`xcode-select -p` 正常，git 與 pre-commit 都可以執行。

## 與 BUG-001 的關係

本問題與 [BUG-001](BUG-001-agy-ends-without-answer-after-permission-denial.md) 來自同一個事件：task 要求 worker 執行 pre-commit，而這本來就不在 worker 的授權範圍內（見下方〈調查結果與處理〉）。本問題不另外修；BUG-001 是「兜底」層：碰到授權邊界時，runner 要回報被拒的工具、路徑與原因，不能遺失這一輪的回報。

pre-commit 失敗的完整呼叫鏈與 log 落在授權範圍外的原因，見 BUG-001 的〈[worker 為什麼讀 pre-commit 的 log](BUG-001-agy-ends-without-answer-after-permission-denial.md#worker-為什麼讀-pre-commit-的-log)〉與〈[與 BUG-003 的關係](BUG-001-agy-ends-without-answer-after-permission-denial.md#與-bug-003-的關係)〉。

## 調查結果與處理（2026-12-05）

### 機制（已確認）

- `/usr/bin/git` 是 xcode-select 的轉接程式（`/usr/bin` 下有 78 個工具共用），沒有設 `DEVELOPER_DIR` 時會讀 `/var/db/xcode_select_link` 找開發者工具目錄。agy 的 terminal sandbox 不允許讀這個檔案，所以 git 失敗。
- 以 `sandbox-exec` 驗證過：設 `DEVELOPER_DIR` 並允許讀開發者工具目錄，git 就能執行。這個做法不採用，理由見下。

### 結論：不修

1. **git 與 pre-commit 不在 worker 的授權範圍內。** worker 只能做授權範圍內的事：讀寫授權的目錄、執行 host 宣告的指令（`test_argv`）。沒有授權的事就不是 worker 的職責，由 main agent 或 user 處理。git 的寫入本來就歸 main agent 或 user，`.git` 對 worker 唯讀。
2. **sandbox 拒絕讀取是 native harness 的行為。** Drydock 只在流程與 native harness 提供的設定上做接近 dry mode 的處理，不替 worker 預先開放系統路徑。
3. **宣告的測試仍可能用到 git。** 例如本例 `tests/unit/release/test_metadata.py` 會呼叫 git。這時被拒的原因由 BUG-001、BUG-002 的修正完整回報給 main agent，由 main agent 決定自己執行或交給 user。host 宣告測試指令時，應只宣告 worker 跑得了的範圍。

### 摘要中各項的處理

| 項目 | 處理 |
| --- | --- |
| 1. pre-commit 不能執行 | 不修：pre-commit 不在 worker 的授權範圍內 |
| 2. 依賴 git 的測試失敗 | 不修：被拒原因的回報由 BUG-001、BUG-002 處理 |
| 3. pre-commit log 寫到 worker 不能讀的地方 | worker 不執行 pre-commit，不再發生；讀取被拒後這一輪無回覆結束的缺陷，由 BUG-001 修正 |
| 〈預期行為〉的三個選項 | 都不採用：分別是開放系統路徑、讓 host 授權系統路徑、改變工具 cache 位置，都在擴大 worker 的範圍去配合原本不屬於它的事 |
| Unix socket 的限制 | native harness 的 sandbox 行為，不處理；被拒原因同樣由回報呈現 |

## 預期行為（原報告，不採用，見〈調查結果與處理〉）

擇一即可：

- sandbox profile 允許讀取 `/var/db/xcode_select_link` 及 Command Line Tools 目錄（`/Library/Developer/CommandLineTools`），讓 `/usr/bin/git` 可以執行；或
- 提供設定讓 host 授權 git（例如在 `workspace_access` 允許額外的唯讀系統路徑），並在文件說明 macOS 上的限制；
- 工具自己寫的 log（例如 pre-commit 的 cache 目錄）應該落在 worker 可讀的位置，例如 `temp_dir` 或 worker workspace 內。

## 重現條件

1. macOS，git 由 Command Line Tools 提供（`/usr/bin/git`）。
2. 以 agy backend `start`，授權一個 git repo 為 worktree。
3. Task 要求在 worktree 執行 `git status` 或 `pre-commit run --all-files`。
4. 觀察指令輸出與 exit code。

## 同一環境的另一個相關限制

`tests/unit/warehouse_runtime/test_api_sockets.py` 的 3 個測試在 sandbox 內失敗，原因是 Unix socket `connect` 回 `[Errno 1] Operation not permitted`（路徑在 `/tmp/as-*`）。這可能是 sandbox 刻意的限制，列在這裡供評估：若是刻意的，文件應說明 worker 無法執行需要 Unix socket 的測試。

## 證據位置

- `~/.drydock-agents/agy/.cache/pre-commit/pre-commit.log`（host 上可讀，traceback 結尾為 `pre_commit.errors.FatalError: git failed`）
- `~/.drydock-agents/agy/.gemini/antigravity-cli/brain/2aa9f9ff-663d-47f1-9f44-01d6f18eb645/.system_generated/steps/52/output.txt`（pytest 失敗清單）與 `steps/56/output.txt`（pre-commit 失敗）
