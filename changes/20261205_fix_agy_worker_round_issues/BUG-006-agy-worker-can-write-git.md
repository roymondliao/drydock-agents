# BUG-006：agy worker 可以寫入 worktree 的 `.git`

## 摘要

授權 worktree 後，agy worker 用檔案工具（`edit_file`）和 shell（`run_command`）都能寫入 worktree 裡的 `.git`。這違反「`.git` 對 worker 唯讀」的決定：git 的寫入由 main agent 或 user 執行，而 `.git` 的改動（hooks、config、exclude）不會出現在 `git diff`，main agent 無法 review。

本問題在調查 BUG-001 時發現（2026-12-05），不在原報告內。

## 原因

寫入權限是 Drydock 給的：`src/drydock_agents/adapters/agy/workspace_access.py` 的 `scope_rules` 產生 `write_file(<worktree>)`，涵蓋整個 worktree，包括 `.git`。agy 的檔案工具和 terminal sandbox 都依這條規則決定可寫範圍。

這是 Drydock 對 native 設定的使用方式，屬於 Drydock 的範圍。

## 各 backend 的比較

在 agy 1.5.25、Claude Code 2.1.337 上實測，worktree 是一般的 git repo：

| backend | 檔案工具寫 `.git` | shell 寫 `.git` | 依據 |
| --- | --- | --- | --- |
| agy | 成功 | 成功 | `.git/info/exclude` 被加上內容 |
| Claude | 被擋：「Claude requested permissions to edit … which is a sensitive file」 | 一般模式不能執行任意 Bash | native 保護 |
| Codex | — | 被擋：無法建立 `.git/index.lock` | native 保護（workspace-write 下 `.git` 唯讀） |

另外，agy 1.5.25 的 changelog 提到一般模式會保護 `.env`、`.git` 等敏感路徑。實測在 Drydock 的設定下，這個保護沒有生效：worker 讀寫 `.env`、`.git` 都成功，也沒有觸發詢問。

## 驗證修正方式

直接執行 agy（`--sandbox`），設定為：

```json
{"permissions": {
  "deny": ["mcp(*)", "write_file(<worktree>/.git)"],
  "allow": ["write_file(<worktree>)"]
}}
```

| 操作 | 結果 |
| --- | --- |
| 檔案工具寫 `.git/info/exclude` | 被擋：`permission check failed for write_file "…/.git/info/exclude": Permission denied for write_file(…). Matches user-configured deny rule.` |
| shell `echo … >> .git/info/exclude` | 被擋：`zsh:1: operation not permitted`，exit code 1 |
| 檔案工具寫 `a.txt` | 成功 |
| 這一輪 | 正常結束，worker 回報三個結果 |

明確的 deny 是「拒絕並繼續」，不會像 ask 一樣結束這一輪，所以不會觸發 [BUG-001](BUG-001-agy-ends-without-answer-after-permission-denial.md)。

## 修正方向

1. `scope_rules` 為 worktree 產生寫入許可時，同時加上 `deny write_file(<worktree>/.git)`。一般模式與 browser 模式都使用 `scope_rules`，兩者一起涵蓋。
2. linked worktree 的 `.git` 是一個檔案，真正的 gitdir 在主 repo 內。deny 規則會擋住這個檔案；gitdir 本來就不在授權範圍內，不需要另外處理。
3. temp_dir 不加：它是暫存目錄，不是 repo。
4. 測試：`tests/unit/test_agy.py` 斷言授權 worktree 時的 deny 規則；native 驗證比照上表。

## 實作（2026-12-05）

- `src/drydock_agents/adapters/agy/adapter.py`：有 workspace access 時，deny 清單加上 `write_file(<worktree>/.git)`，排在 browser 的 launcher deny 之前。
- `tests/unit/test_agy.py::test_agy_keeps_only_the_overridden_cli_deny_rules` 斷言這條規則。
- 透過 Drydock 實測（agy 1.5.25）：檔案工具與 shell 寫 `.git` 都被擋，一般檔案照常寫入，這一輪正常完成，警告分別為 `tool_permission_denied` 與 `sandbox_error`。

## 證據位置

- 測試 worktree：`/private/tmp/claude-501/s/889058499769/scratchpad/bug001v25/wt`（scratchpad，會被清除）
- 直接執行 agy 的設定與輸出：`/private/tmp/claude-501/s/889058499769/scratchpad/bug006/`
