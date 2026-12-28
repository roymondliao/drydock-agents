---
id: TASK-008
title: HumanEval 接上同一條路徑（S5）
status: todo
depends_on: [TASK-011]
---

# TASK-008 HumanEval 接上同一條路徑（S5）

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E3、E9](README.md#驗收條件)

## 起點與交付

[TASK-004](TASK-004-claude.md)。把第二個題庫接到 S1 的 Harbor Trial 路徑。依 [Harbor Adapters](https://github.com/harbor-framework/adapters) 的目錄慣例撰寫 HumanEval adapter，範本參考 evoeval，產生的 task 目錄以 `harbor lint` 檢查並記錄 task digest。先以一題、一家跑通，再擴大到題單五題與其他已放行的家。

## 實作範圍

- 先用最簡路徑實跑一題：adapter 產生的 task 交給 S1 的同一個執行器，Harbor 在同一容器執行原題測試。實跑後再判斷是否需要獨立 verifier 容器，只有在同一容器無法滿足下列條件時才加。
- 兩模式只取得原 prompt、相同交付規則及全新工作目錄。按 [交付規則](LLD.md#容器與執行契約) 原樣取一份 completion.py，不補寫、不重試、不在 Host 執行 completion。
- 驗收階段無外網、無憑證（沿用驗收前清理），記錄判分、超時來源和清理狀態。
- 以測試替身產生一通過、一失敗。正向測試資料只供隔離測試使用，禁止將參考解或測試注入正式任務。

## 驗收

在 `evaluation/` 預覽選題可用 `uv run --locked python -m drydock_eval plan --campaign preview --suite humaneval`。

- 離線測保留前導空白、缺檔、連結、越界、語法錯誤及 Markdown 圍欄。
- Docker 單題配對：錯誤答案進品質分母，驗證環境故障另列，單側通過不產生節省率。
- 經使用者授權後，以已放行的家各跑一題真實配對，報告新增 HumanEval 分組。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked pytest -q tests/unit/test_humaneval.py
```
