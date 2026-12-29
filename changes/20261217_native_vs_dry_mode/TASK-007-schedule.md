---
id: TASK-007
title: 擴大到完整題單與中斷續跑（S4）
status: done
depends_on: [TASK-011]
---

# TASK-007 擴大到完整題單與中斷續跑（S4）

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E7、E10](README.md#驗收條件)

## 起點與交付

[TASK-004](TASK-004-claude.md)，以及已完成的 TASK-005、TASK-006 中可用的家。把單題路徑擴大到題單的十題 Terminal-Bench，並加入排程與中斷續跑。交付 scheduler.py，擴充 capacity.py、store.py 及命令入口。先以替身驗證排程，再以已放行的家跑真實批次。

## 實作範圍

### 依序執行的批次

**選題與來源**

- `run --live --harness H --model M --campaign C --all-selected` 依題單順序跑該家全部題目，可用 `--suite` 縮小。一次只有一個 trial，同一題的兩個模式接連執行，先後依題單既有規則交替。`--suite --task` 的單題配對維持不變，也走同一條路徑。`--live` 必須指定 `--harness`。
- manifest 的 suite 加上 `path`，為題目目錄相對於 `.eval-run/sources/` 的位置：`terminal-bench-2-1` 與 `humaneval/tasks`。題目資料夾名稱為題號把 `/` 換成 `-` 後轉小寫。`--source` 改為選填，只在單題配對時覆寫該題目錄。

**派工前檢查**。送出任何模型請求前，檢查全部選定題目：來源雜湊、題目映像、平台 Runtime、邊界紀錄、CLI 版本與設定一致、登入檔存在。一次列出所有問題並以 exit 3 結束，不派工。

**停止條件**。以下情況記錄當次結果後停止整批，其餘保持未執行：

| 情況 | reason | exit |
| --- | --- | --- |
| 額度用完或限流 | `rate_limited` | 3 |
| 登入失效 | `login_unavailable` | 3 |
| 憑證掃描失敗、清理失敗 | 沿用既有 | 3 |
| Ctrl+C | 當次 trial 跑完、驗收並保存後停止；再按一次才取消 | 130 |

答錯、逾時與單題執行失敗不停止，繼續下一個。

**紀錄**。`plan.json` 記錄評測版本（`evaluation/pyproject.toml` 的 version），報告一併列出。執行出問題並保留原始檔案時，結果的 `observed.retained_trial` 記錄 `retained-trials/` 下的目錄名稱。

**續跑**。原命令加 `--resume`：

- 已有結果的不重跑。harness、模型、effort、CLI 版本、評測版本、Runtime 或題單與原批次不同時拒絕。
- 上次中斷時已送出但沒有結果的標為 `unknown`，不重送。
- `rate_limited` 與 `login_unavailable` 沒有可判定的結果，續跑時以下一個序號重新執行，原紀錄保留。主報告採第一筆不屬於這兩種原因的結果，因此不會挑選成績。

**報告**。每個 trial 完成後重建報告，未完成的批次也能讀。

**錯誤分類**。`sandbox/measure.py` 目前在整段輸出中比對關鍵字，會把含 `oauth2` 網址的錯誤誤判為登入失效。改為只看錯誤欄位與 stderr，先判斷額度，再判斷登入：

| 來源 | 錯誤欄位 |
| --- | --- |
| Claude Code Native | 結果的 `result`（`is_error` 時）與 `errors` |
| Codex Native | `turn.failed` 的 `error.message`、`error` 事件的 `message` |
| agy Native | `result` 事件的 `error` |
| Dry | `error` 物件；`error.code` 為 `authentication_failed` 時直接判為登入失效 |

額度訊息依實際字串：Codex `hit your usage limit`、agy `Individual quota reached`，以及 Claude Code 的 `hit your … limit`、`usage limit reached`、三家的 `rate limit`、`429`、`RESOURCE_EXHAUSTED`。登入訊息沿用 Drydock 各家 `error_handler.py` 的規則。原始訊息仍不離開容器。

### 不做與暫緩

- **不同家同時執行**：由 [TASK-012](TASK-012-parallel-harnesses.md) 交付。
- **SQLite 暫緩**：現有 JSON 紀錄已有原子寫入、批次鎖與續跑狀態，需要跨批次查詢時再採用，設計見 [LLD](LLD.md#sqlite-持久化暫緩)。

## 驗收

在 `evaluation/` 預覽選題可用 `uv run --locked python -m drydock_eval plan --campaign preview --suite terminal-bench-2.1`。

- 離線（替身）：十五題依序派工與模式交替；一題缺映像或雜湊不符時零派工並列出全部問題；額度用完、登入失效、掃描失敗時停止且其餘未執行；答錯與逾時繼續；續跑只補未完成、以新序號重跑額度中斷的那一次，主報告採正確的一筆；設定改變時拒絕；送出後中斷標為 `unknown` 且不重送；第一次 Ctrl+C 保存當次結果後以 130 結束。
- 離線：三家兩模式的額度、登入與一般錯誤各有案例，含 `oauth2` 網址的 `Eligibility check failed` 不得判為登入失效，工具輸出中出現 `429` 或 `quota` 不得判為額度用完。
- Docker：重建兩個平台的 Runtime 並重跑邊界檢查。十題 Terminal-Bench 映像已下載，十五題預檢全部通過。
- 經使用者授權後，以一家跑完整十五題。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked pytest -q tests/unit/test_schedule.py
```

## Review 後驗證紀錄

2026-12-28，第一段：

- 離線測試 `138 passed`，pre-commit 通過。
- Review 補充：live 批次在獨立 session 執行。終端機的 Ctrl+C 會送給整個前景程序組，否則當次 trial 的 docker 指令會一起中斷。額度判斷不接受單獨出現的 `429`，須與狀態碼或錯誤字樣相連。
- arm64 Runtime 重建為 `eda2e9eb…`，邊界檢查六項通過，無殘留容器。
- amd64 Runtime 重建為 `e2b745df…`，邊界檢查六項通過，無殘留容器。
- 十五題預檢第一次擋下 `regex-chess`：官方 Dockerfile 的 `pip install chess` 沒有固定版本，`harbor lint` 因此失敗。題目使用官方已建好的映像並固定 digest，這項寫法建議不影響執行，因此把 lint 從派工前檢查移除，只留給自行轉換的題目。
- 移除 lint 後重跑：離線測試 `138 passed`，兩個平台的邊界檢查各六項通過，Codex 十五題（三十次）預檢全部通過，耗時 31 秒，沒有送出模型請求，無殘留容器。
- 加入評測版本與保留目錄的紀錄後再次重跑：離線測試 `139 passed`，兩個平台的邊界檢查各六項通過，Codex 十五題預檢全部通過，無殘留容器。
- 開跑前發現 Dry 受 Drydock 每輪預設 900 秒限制，時限較長的四題（`regex-chess`、`circuit-fibsqrt`、`distribution-search`、`large-scale-text-editing`）會比 Native 提早中止。改為固定傳入 `--timeout-s 14400`，由 Harbor 依題目時限中止兩個模式。修正後離線測試 `139 passed`，兩個平台的邊界檢查各六項通過，HumanEval/0 接線配對兩模式 reward 1，Codex 十五題預檢（`gpt-6.1-terra`、`max`）全部通過，無殘留容器。
- 2026-12-28 真實批次 `codex-gpt-6-1-terra-max`（`gpt-6.1-terra`、`max`）：十五題三十次一次跑完，exit 0，兩模式皆 15/15，無錯誤、逾時、保留目錄或殘留容器。總時間 Native 3,369 秒、Dry 3,432 秒；總 tokens Native 3,463,647、Dry 3,842,046，逐題差異方向不一致。
- 2026-12-28 至 29 真實批次 `claude-sonnet-5-6-medium`（`claude-sonnet-5-6`、`medium`）：十五題三十次一次跑完，exit 0，兩模式皆 15/15，無錯誤、逾時、保留目錄或殘留容器。總時間 Native 2,366 秒、Dry 1,784 秒，差異集中在少數題目；總 tokens Native 1,095,013、Dry 556,407，十五題 Dry 都較少。兩模式的用量都取自 Claude Code 結果的同一個 `usage` 欄位。
- 真實批次沒有遇到額度用完或登入失效，續跑只有離線測試驗證。
