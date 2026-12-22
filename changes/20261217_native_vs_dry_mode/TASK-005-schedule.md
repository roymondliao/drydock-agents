---
id: TASK-005
title: 雙槽補位與中斷後安全續跑
status: in_progress
depends_on: [TASK-003]
---

# TASK-005 雙槽補位與中斷後安全續跑

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E7、E10](README.md#驗收條件)

## 起點與交付

[TASK-003](TASK-003-terminal.md)。沿用 TASK-002 的全序清單與 TASK-003 的獨占租約。交付 scheduler.py，擴充 capacity.py、store.py 及命令入口。以可控制完成順序的兩種題庫替身執行，不依賴真實登入。

## 實作範圍

- 落實 [雙槽與持久化](LLD.md#雙槽與持久化)，由同一排程器負責 fixture、sandbox 與未來 live。採 Dynamic Pair-first，允許經驗證的同對並行及跨題補位。以 SQLite 交易原子保留跨程序資源。
- 將舊版 JSON 與 marker 判定改為 SQLite 單一來源，交付 callback、Ctrl+C 排空、resume、rerun、冷卻、回收盤點和每題部分報告。以持久化狀態區分尚未送出、可能送出和已完成，保留原順序、等待、重疊及實際負載。
- 確認兩個不同批次不能繞過全機上限。預留單槽獨占能力，讓登入及建置也使用同一套容量控制。

## 驗收

- 執行 [E10 全部案例](VALIDATION.md#映像與排程驗收案例)。三題 18 筆，第一題 Claude 雙模式先跑，Dry 先完成補 Codex Native，Native 再完成補 Codex Dry。測同來源不同別名、雙容器獨占與未知需求。
- 兩個 OS 程序搶租約，另用無密鑰 Docker 確認實際峰值。注入限流、磁碟失敗、送出前後崩潰、清理失敗及中斷。未知不重送，殘留佔額，全部限流時結束。
- 續跑跳過已完成，重跑另存 #2，拒絕設定漂移。單槽與雙槽不可混配。交付可重播事件序列及部分報告。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked python -m unittest checks.check_schedule
```
