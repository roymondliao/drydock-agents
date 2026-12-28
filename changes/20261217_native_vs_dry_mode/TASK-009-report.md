---
id: TASK-009
title: 完整批次與最終報告（S6）
status: todo
depends_on: [TASK-007, TASK-008]
---

# TASK-009 完整批次與最終報告（S6）

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E5、E6、E7、E8、E10](README.md#驗收條件)

## 起點與交付

[TASK-007](TASK-007-schedule.md)、[TASK-008](TASK-008-humaneval.md)。整合三家與兩種題庫，跑完整 45 對並產生最終報告。擴充 report.py、操作說明及 VALIDATION.md。沿用 TASK-001 的量測案例及 TASK-007 的 SQLite schema 和恢復規則。不得在 report 時自動補跑缺項。

## 實作範圍

- 依 [報告規則](LLD.md#量測與離線報告) 從 SQLite 按題庫與 harness 動態分組，產生逐題明細與摘要，支援 Markdown、JSON、CSV 匯出。列首次嘗試、額外重跑、未執行、延後、受阻、實際負載與覆蓋限制。各模式分列分母及通過率百分點差。
- 完整離線替身與部分批次都需可重算。禁止把缺值補零、跨設定湊對或將任務次數當請求數。
- 更新安裝、預覽、doctor、單對試跑、恢復與報告步驟。整理 E1–E10 各項證據及未放行原因，不發布或上傳。

## 驗收

在 `evaluation/` 預覽選題可用 `uv run --locked python -m drydock_eval plan --campaign preview --suite terminal-bench-2.1`。

- 以 90 筆替身及部分紀錄各產生六組，含整家受阻。驗證 LLD 三題時間案例的中位數為 10 秒、8 秒與 −15%，並檢查快取、單側缺值、逾時、限流及分母為零。
- 改變資料列插入順序重算仍逐位元相同。注入重跑、跨批次、設定變更、未知 schema、假密鑰與聊天內容，確認拒絕衝突且不洩漏。報告期間沒有模型、Docker 或網路操作。
- E5 至少一家有兩題庫真實配對才可通過。完整 90 筆正式執行經使用者授權後進行，不屬於自動驗收。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked pytest -q tests/unit/test_report.py
```
