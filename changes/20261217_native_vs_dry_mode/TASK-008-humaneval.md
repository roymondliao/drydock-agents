---
id: TASK-008
title: HumanEval 接上同一條路徑（S5）
status: done
depends_on: [TASK-011]
---

# TASK-008 HumanEval 接上同一條路徑（S5）

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E3、E9](README.md#驗收條件)

## 起點與交付

[TASK-004](TASK-004-claude.md)。把第二個題庫接到 S1 的 Harbor Trial 路徑。依 [Harbor Adapters](https://github.com/harbor-framework/adapters) 的目錄慣例撰寫 HumanEval adapter，範本參考 evoeval，產生的 task 目錄以 `harbor lint` 檢查並記錄 task digest。先以一題、一家跑通，再擴大到題單五題與其他已放行的家。

## 實作範圍

**Adapter**。放在 `evaluation/adapters/humaneval/`，含 `adapter.py`、`run_adapter.py` 與 `templates/`。

- `run_adapter.py --source <HumanEval.jsonl.gz> --output <目錄>` 核對壓縮檔 SHA-256 與題單一致後，只轉換題單列出的題目，每題一個資料夾（`humaneval-0` 等），並印出各題寫入題單所需的雜湊。輸出資料夾已存在時拒絕覆寫。相同輸入每次產生相同位元組。
- 來源檔為上游固定 commit 的 `data/HumanEval.jsonl.gz`，由使用者下載到 `evaluation/.eval-run/sources/humaneval/`。

**每題的 Harbor task**

| 檔案 | 內容 |
| --- | --- |
| `instruction.md` | 固定交付指示加上原 prompt，逐字保留。要求把接在 prompt 後面的程式碼寫入 `/app/completion.py`，不加 Markdown 圍欄 |
| `task.toml` | 1 CPU、2 GiB、無外網、agent 與 verifier 時限；`docker_image` 為本機建置的 `drydock-eval-humaneval:<adapter 版本>` |
| `environment/Dockerfile` | 以固定 digest 的 Python 映像為基底，`WORKDIR /app` |
| `tests/` | 原題測試、entry point 與評分腳本，agent 結束後才由 Harbor 放入容器 |
| `solution/solve.sh` | 原參考解，只供 oracle 驗證轉換是否正確，不進入 agent 容器 |

**評分**。在同一容器內執行，不另開 verifier 容器。

- 原樣讀取 `/app/completion.py`，不修補、不重排、不擷取 Markdown。缺檔、連結、非一般檔案、超過 1 MiB、不是 UTF-8 都是 reward 0。
- 執行 `prompt + completion + test + check(entry_point)`。以非 root 帳號在子程序執行，時限 10 秒，不能改寫 reward。
- 只有測試確實執行到最後才算通過。completion 提早以 `sys.exit(0)` 或 `os._exit(0)` 結束時為 reward 0。
- 逾時、語法錯誤、斷言失敗都是 reward 0。評分腳本本身故障時不寫 reward，由執行器列為環境故障。

**題單與執行路徑**

- HumanEval 各列的 `revision`、`source_sha256`、`verifier_sha256` 改為轉換後 task 的 Harbor digest、目錄雜湊與 `tests/` 雜湊，`peak` 改為 2（題目容器加網路代理），與 Terminal-Bench 使用同一套核對。suite 的 `url` 改為固定 commit 的檔案網址。
- `smoke` 與 `run --live` 對兩種取得方式走同一個執行器。`--runtime` 省略時依該題平台選擇 Runtime 標籤。
- `run --live` 取消只能跑 `polyglot-c-py` 的限制，改為題單內任一單題配對。多題批次由 TASK-007 處理。
- 刪除舊的 HumanEval 獨立執行器：`humaneval.py`、`run --sandbox`、`sandbox/legacy.Dockerfile`、`build.sh humaneval` 與只供它們使用的檔案和測試。

HumanEval 使用 `linux/arm64`，須另建 arm64 Runtime，並以 HumanEval 題目完成該平台的一次性邊界檢查。

## 驗收

在 `evaluation/` 預覽選題可用 `uv run --locked python -m drydock_eval plan --campaign preview --suite humaneval`。

- 離線：轉換結果可重現；prompt、測試與參考解逐字保留（含前導空白、引號與反斜線）；`instruction.md` 不含測試與參考解；來源雜湊不符、題號不存在、輸出已存在時拒絕；缺檔、連結、過大、非 UTF-8、語法錯誤、Markdown 圍欄、提早結束與逾時都是 reward 0。
- Docker：五題都通過 `harbor lint`。五題以參考解得 reward 1，以錯誤答案、無限迴圈與提早結束得 reward 0。
- Docker：單題接線與替身配對走完整 Harbor Trial，無殘留；arm64 邊界檢查六項通過並寫入紀錄。
- 經使用者授權後，以已放行的家跑真實配對，報告新增 HumanEval 分組。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked pytest -q tests/unit/test_humaneval.py
```

## Review 後驗證紀錄

2026-12-28 Reviewer 重播（arm64 Runtime `56e800f0…`，題目映像 `75224921…`）：

- 離線測試 `126 passed`，pre-commit 通過。重新轉換的五題逐位元相同，雜湊與題單一致。
- 五題在題目映像內評分：參考解與重寫整個函式的答案 reward 1；錯誤答案、缺檔、Markdown 圍欄、`sys.exit(0)`、`os._exit(0)`、嘗試改寫 reward 檔皆為 0；無限迴圈 10 秒逾時為 0。
- 完整 Harbor Trial：`HumanEval/0` 接線配對兩模式 reward 1；`HumanEval/132` 替身配對兩模式 reward 0（替身不作答）；皆為不同容器、RW=false、無殘留。
- arm64 邊界檢查六項通過，紀錄寫入。
- 2026-12-28 真實配對 `codex-humaneval-first`（`HumanEval/0`、`gpt-6.3-astra`、CLI 0.179.0，僅供流程驗證，不列入正式結果）：兩個不同容器，題目映像與 arm64 Runtime 相同，兩模式 reward 1，Native 9.99 秒，Dry 13.46 秒，用量皆有紀錄，無殘留容器。
- 尚未以真實模型執行：Claude Code 與 agy 的 HumanEval，以及其餘四題。
