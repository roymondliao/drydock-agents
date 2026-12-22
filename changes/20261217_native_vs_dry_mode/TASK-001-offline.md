---
id: TASK-001
title: 離線跑完一對並重算報告
status: done
depends_on: []
---

# TASK-001 離線跑完一對並重算報告

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E1、E6](README.md#驗收條件)

> 此卡記錄 `7883f18` 已完成的基線。新版介面和持久化規則見 [LLD](LLD.md)，不以舊旗標或 JSON 實作約束後續任務。

## 起點與交付

無前置任務。接手工作目錄中的 pyproject.toml、uv.lock、.gitignore、smoke*.py 及 src/drydock_eval。逐檔確認後將可重現的基線納入本任務交付。缺少 PoC 時依 [離線證據](VALIDATION.md#初始-poc-紀錄) 重建同一案例。保留獨立 uv 專案、Harbor 0.29.0 與既有 DryModeAgent 載入點。

## 實作範圍

- 交付 __main__.py、agent.py、measure.py、store.py、report.py 的最小單對路徑及 checks 套件。定義 TrialSpec、TrialResult、backend 介面，先只支援固定 fixture。替身命令僅處理固定測試輸入，禁止載入外部任務。
- 使用同一模擬 Claude 分別直呼和經真實 dry-worker CLI 派工。用假時鐘和交付檔判定結果，保存兩筆 JSON 與 Markdown。隔離暫存 OS 帳號，不改產品程式。
- report 必須能在不載入 Harbor、不執行 harness 的情況下重建。標明 fixture，不得併入 live。

## 驗收

- 從乾淨 checkout 分別 uv sync --locked，確認根專案依賴未引入 Harbor。重跑 evaluation/smoke.py，驗證換行與引號、私有 cwd 和指定交付路徑。
- run --fixture --campaign demo 後 report --campaign demo。確認輸入 16、快取 3、未快取 13、輸出 7、總計 23。刪除測試暫存目錄內的報表再重建，內容完全相同。
- 測零值、缺值、失敗及輸出混入假密鑰。交付可供下游直接建立的替身 backend 和 JSON 樣本。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked python -m unittest checks.check_offline
```
