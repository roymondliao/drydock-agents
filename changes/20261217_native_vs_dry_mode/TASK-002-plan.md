---
id: TASK-002
title: 預覽固定題單與新增試次
status: done
depends_on: [TASK-001]
---

# TASK-002 預覽固定題單與新增試次

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E2](README.md#驗收條件)

> 此卡記錄 `7883f18` 已完成的基線。新版介面和持久化規則見 [LLD](LLD.md)，不以舊旗標或 JSON 實作約束後續任務。

## 起點與交付

[TASK-001](TASK-001-offline.md)。沿用 TASK-001 的命令入口與結果讀取器。交付 manifests/v1.json、manifest.py、plan.py 及 plan 子命令。題單是後續所有正式工作共同輸入。

## 實作範圍

- 先記錄候選集、排序和排除準則，再從 HumanEval 固定 commit 取 5 題、Terminal-Bench 2.1 @5 取 10 題。逐題固定來源、revision、校驗值與執行條件，參照 [題單規格](LLD.md#題單和計畫)。保留真實題號，禁止以替身或自編題補足。
- 將來源核對與離線 plan 分開。紀錄人工核對方法及無法確認的資源需求。資料未固定不得啟用正式 run。
- 提供完整 PairSpec 和兩模式 TrialSpec，先輪替再篩選，讀取現有進度計算新增上限。

## 驗收

- 空批次 plan --campaign pilot 應有 15 題、45 對、90 筆。單家 15 對、單題 3 對、單題單家 1 對。已完成一對後全選最多新增 88 筆。
- 僅選第二題仍優先 Codex Dry。拒絕重複 ID、失序、版本或校驗值變動、空選。離線測試禁止網路、Docker、登入與模型呼叫。
- 交付題單版本、選題紀錄及可供兩條容器路徑重用的單題選取範例。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked python -m unittest checks.check_plan
```
