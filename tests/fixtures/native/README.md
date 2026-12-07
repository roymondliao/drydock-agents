# 原生登入失敗測試資料

此目錄的 `<backend>/not-logged-in.*` 從 `changes/20261205_per_adapter_error_mapping/evidence/` 原樣複製，位元組與來源相同。以下保留[來源盤點](../../../changes/20261205_per_adapter_error_mapping/INVENTORY.md)的案例、版本、擷取指令與退出碼。

| 案例 | harness 版本 | 指令 | 退出碼 |
| --- | --- | --- | --- |
| `claude/not-logged-in.*` | Claude Code 2.1.337 | `echo "say hi" \| CLAUDE_CONFIG_DIR=<空目錄> HOME=<空目錄> claude -p --output-format json` | 1 |
| `codex/not-logged-in.*` | Codex CLI 0.174.0 | `CODEX_HOME=<空目錄> HOME=<空目錄> codex exec --json --skip-git-repo-check "say hi" < /dev/null` | 1 |
| `agy/not-logged-in.*` | agy 1.5.25 | `echo '{"event":"user","message":{"content":"say hi"}}' \| HOME=<空目錄> agy --input-format stream-json --output-format stream-json` | 1 |

harness 改變措辭時，以相同方式取得新輸出並新增案例；舊版仍受支援時，保留該版本的舊案例。
