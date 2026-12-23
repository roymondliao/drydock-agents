---
id: TASK-004
title: 隔離驗收單份 HumanEval completion
status: in_progress
depends_on: [TASK-003]
---

# TASK-004 隔離驗收單份 HumanEval completion

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E3、E9](README.md#驗收條件)

## 起點與交付

[TASK-003](TASK-003-terminal.md)。沿用 TASK-003 的準備、租約、計時與回收介面。依 [Harbor Adapters](https://github.com/harbor-framework/adapters) 的目錄慣例撰寫 HumanEval adapter，範本參考 evoeval，產生的 task 目錄以 `harbor lint` 檢查並記錄 task digest。以 smoke --docker 驗證共用的 Harbor Trial 執行器。保留現行獨立驗證邏輯作為比對基準。使用單筆租約契約，相容後續雙槽。

## 實作範圍

- 題單選一題，兩模式只取得原 prompt、相同交付規則及全新工作目錄。不同題共用固定 Python 環境和相容的唯讀 Runtime。以來源、adapter 和模板版本核對轉換快取。
- 按 [交付規則](LLD.md#容器與執行契約) 原樣取一份 completion.py。透過 Harbor artifacts 收集交付檔。先回收 agent，再以無網路、無密鑰且不掛 Runtime 的獨立 verifier 容器執行原題測試。記錄判分、超時來源和清理狀態。
- 以測試替身產生一通過、一失敗。正向測試資料只供隔離測試使用，禁止將參考解或測試注入正式任務。

## 驗收

- 離線測保留前導空白、缺檔、連結、越界、語法錯誤及 Markdown 圍欄。確認不補寫、不重試、不在 Host 執行 completion。
- 另跑 Docker 單題配對。驗證 verifier 無外網與認證，錯誤答案進品質分母，驗證環境故障另列，單側通過不產生節省率。
- 交付兩個題庫共用的呼叫範例與無憑證驗收紀錄。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked python -m unittest checks.check_humaneval
```
