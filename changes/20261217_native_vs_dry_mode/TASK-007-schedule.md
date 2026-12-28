---
id: TASK-007
title: 擴大到十題 Terminal-Bench 與雙槽續跑（S4）
status: todo
depends_on: [TASK-011]
---

# TASK-007 擴大到十題 Terminal-Bench 與雙槽續跑（S4）

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E7、E10](README.md#驗收條件)

## 起點與交付

[TASK-004](TASK-004-claude.md)，以及已完成的 TASK-005、TASK-006 中可用的家。把單題路徑擴大到題單的十題 Terminal-Bench，並加入排程與中斷續跑。交付 scheduler.py，擴充 capacity.py、store.py 及命令入口。先以替身驗證排程，再以已放行的家跑真實批次。

## 實作範圍

- 十題逐題確認映像已 pull、預檢通過；題目說明若需要網路，把主機加入該題 `allowed_hosts`（v1 十題皆不需要）。
- 落實 [雙槽與持久化](LLD.md#雙槽與持久化)，同一排程器負責 fixture、sandbox 與 live。採 Dynamic Pair-first，允許經驗證的同對並行及跨題補位。以 SQLite 交易原子保留跨程序資源。
- 將 JSON 與 marker 判定改為 SQLite 單一來源，交付 callback、Ctrl+C 排空、resume、rerun、冷卻、回收盤點和每題部分報告。以持久化狀態區分尚未送出、可能送出和已完成，保留原順序、等待、重疊及實際負載。
- 兩個不同批次不能繞過全機上限。登入及建置也使用同一套容量控制。

## 驗收

在 `evaluation/` 預覽選題可用 `uv run --locked python -m drydock_eval plan --campaign preview --suite terminal-bench-2.1`。

- 執行 [E10 全部案例](VALIDATION.md#映像與排程驗收案例)。三題 18 筆，第一題 Claude 雙模式先跑，Dry 先完成補 Codex Native，Native 再完成補 Codex Dry。測同來源不同別名、雙容器獨占與未知需求。
- 兩個 OS 程序搶租約，另用無密鑰 Docker 確認實際峰值。注入限流、磁碟失敗、送出前後崩潰、清理失敗及中斷。未知不重送，殘留佔額，全部限流時結束。
- 續跑跳過已完成，重跑另存 #2，拒絕設定漂移。
- 經使用者授權後，以已放行的家跑十題真實批次或其子集，部分報告可隨時重建。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked pytest -q tests/unit/test_schedule.py
```
