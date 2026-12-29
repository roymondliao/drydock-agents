---
id: TASK-011
title: 題庫以資料集全名識別
status: done
depends_on: [TASK-004]
---

# TASK-011 題庫以資料集全名識別

[題單和計畫](LLD.md#題單和計畫) · [驗收 E2](README.md#驗收條件)

## 起點與交付

[TASK-004](TASK-004-claude.md)。目前 suite 只有 `terminal` 與 `humaneval` 兩個代號（`manifest.py` 的 `SUITES`），同時代表兩件事：題目怎麼取得（Terminal-Bench 從 Harbor registry 下載；HumanEval 依 [TASK-008](TASK-008-humaneval.md) 由 adapter 轉成 Harbor task），以及要讀 manifest 中的哪一組資料集來源與版本。資料集版本只寫在 manifest 的 `terminal`、`terminal_revision` 等欄位，從 `--suite`、pair ID、紀錄與報表都看不出題庫版本。日後改用 Terminal-Bench 3.1 時，suite 仍會叫 `terminal`。

本任務把 suite 改為資料集全名，例如 `terminal-bench-2.1` 與 `humaneval`。題目取得方式改由 manifest 中每個 suite 宣告，程式依取得方式分派，不再比對 suite 名稱。新增同一取得方式的題庫版本只需新增 manifest 項目，不改程式邏輯。

排在 TASK-005 至 008 之前，之後各任務直接使用新名稱。

## 實作範圍

- manifest 改為新版 schema。每個 suite 以全名為鍵，宣告：
  - 題目取得方式：`registry`（Harbor 資料集）或 `adapter`（上游資料經 adapter 轉成 Harbor task）。
  - 資料集來源與版本：`registry` 為 Harbor 資料集參照（如 `terminal-bench/terminal-bench-2-1@5`）與 revision；`adapter` 為上游來源 URL、SHA-256 與 adapter 版本。
  - 題目列的 `suite` 欄位改用全名。題庫順序、題庫內連續序號與其他檢查規則不變。
- `SUITES` 改由 manifest 讀出，不在程式寫死。`--suite` 的可選值與 `plan` 篩選依 manifest 驗證，未知名稱回報錯誤。
- suite 名稱限制為小寫英數、`.` 與 `-`，可直接用於 pair ID 前綴。pair ID 的雜湊仍包含 suite 與資料集版本。
- `campaign.py`、`terminal.py`、`live.py` 依 suite 的取得方式分派。目前寫死 `"terminal"` 的判斷（如 `campaign.py` 選 Docker 路徑、`terminal.py` 找題目列、`live.py` 限制的題庫）改為依取得方式或 manifest。
- 紀錄、報表與 `plan` 輸出顯示全名。報表依 suite 分組的方式不變。
- manifest 變更會改變 `MANIFEST_SHA256`。既有 `.eval-run/results/` 下的 campaign 會因題單雜湊不符被拒絕續跑，屬預期行為。TASK-004 的驗證 campaign 不需遷移，可刪除後以新名稱重跑。
- 同步更新 `evaluation/README.md` 的指令範例、[LLD 的題單段落](LLD.md#題單和計畫)、SYSTEM_DESIGN 中提到 suite 的段落，以及 TASK-005 至 009 的指令。

## 驗收

- `evaluation/src/` 不再以字串常數比對 suite 名稱。
- 離線測試涵蓋：
  - manifest 新增同一取得方式的第二個 suite（測試用假資料，例如 `terminal-bench-9.9`）時，`plan --suite` 可選取該 suite，且走與 `terminal-bench-2.1` 相同的路徑，不需改程式。
  - 未知 suite 名稱、不合規的名稱、缺少取得方式的 manifest 都被拒絕。
  - 同一題號在不同 suite 版本下產生不同的 pair ID。
- 原有測試全數通過，`plan` 對題單仍預覽 90 筆。
- Docker 重播一次 `polyglot-c-py` 接線配對，紀錄中的 suite 為 `terminal-bench-2.1`。
- pre-commit 通過。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked pytest -q
```

## Review 後驗證紀錄

2026-12-28 Reviewer 重播：

- 離線測試 `116 passed`，pre-commit 通過。`plan` 對完整題單預覽 90 筆，`--harness codex` 為 30 筆，`--suite terminal-bench-2.1 --harness codex` 為 20 筆。未知名稱與舊名稱 `terminal` 都以 exit 2 拒絕。
- Docker 接線配對（`polyglot-c-py`，codex 替身）兩模式 reward 1，兩個不同容器，RW=false，無殘留。`smoke` 的輸出不含 suite 欄位，因此「紀錄中的 suite 為全名」由 `plan` 輸出與離線測試確認，真實配對的紀錄待下次執行時核對。
- 儲存計畫時不再依鍵名排序，因為 `suites` 的順序就是題庫順序。
