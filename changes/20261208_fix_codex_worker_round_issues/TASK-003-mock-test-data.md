---
id: TASK-003
title: 測試資料改用 mock，移除擷取的原始輸出
status: done
depends_on: [TASK-001, TASK-002]
---

## 目標

專案是公開的，擷取的原始輸出不進版控（[README 的定案 7](README.md#定案)）。Codex 指令警告的兩個測試改用寫在測試裡的事件；刪除兩份擷取的測試資料檔；`src` 裡指向 `evidence/` 的引用改指向 `tests/fixtures/native/`。

## 實作

依 [LLD §8](LLD.md#8-task-003-的修改)，文字照抄，不要改寫。

1. 刪除 §8.1 的兩個檔案（用 `rm`，不要用 git 指令）。
2. 依 §8.2 把 `tests/fixtures/native/README.md` 換成 LLD §3.1 的內容。
3. 依 §8.3 做六項替換：`tests/unit/test_codex.py` 三項，三個 adapter 的 `error_handler.py` 各一項。

本任務不修改其他檔案。`changes/` 底下的文件與 `evidence/` 資料夾由 Claude 處理，不要動。

## 驗收條件

- [ ] 本任務變更的檔案只有：`tests/unit/test_codex.py`、`tests/fixtures/native/README.md`、三個 `src/drydock_agents/adapters/{claude,codex,agy}/error_handler.py`，以及刪除的兩個測試資料檔。
- [ ] `uv run pytest tests/unit -q` 通過。
- [ ] `ls tests/fixtures/native/codex` 只列出 `not-logged-in.stderr` 與 `not-logged-in.stdout`。
- [ ] `grep -rn "evidence/" src` 沒有結果。
- [ ] 不要 commit，不要執行 pre-commit，不要執行 git 指令；回報變更檔案清單與測試結果，交給 review（見 [README 的流程](README.md#流程)）。

LLD 的原文在目標檔案中找不到、或出現不只一次時，停下來回報確切位置，不要自行調整。
