---
id: TASK-005
title: 接入 Runner 生命週期及結果傳遞
status: completed
---

## 接入 Runner 生命週期及結果傳遞

前置任務：003、004。[設計細節](LLD.md)

> 本頁保留原版本的交付與驗收紀錄。Host runner 遷移依 [TASK-007](TASK-007-host-runtime.md) 與 [TASK-008](TASK-008-host-acceptance.md) 執行。

## 工作內容

把 BrowserRound 接到 Runner._perform。準備成功後，透過原有任務 JSON 告知 worker 確切的 /bin/sh 調用方式。結束時由 Core 彙整結果，交由 CLI 與 MCP 輸出。

[System Design](SYSTEM_DESIGN.md#派工流程) · [LLD](LLD.md#回合生命週期) · [既有程式入口](../../src/drydock_agents/core/runner.py)

## 驗收條件

- [x] 讓 fixture 在準備階段失敗，斷言 harness 啟動次數為零；再讓 harness 正常回覆但從未呼叫 launcher，斷言整輪失敗、browser_test.status 為 not_run。
- [x] 第一次測試失敗，修正後重跑成功，且 worker 回覆通過驗證時，斷言整輪完成、兩筆 attempt 皆保留。另造 worker 與測試同時失敗案例，驗證保留 worker 診斷及獨立的測試紀錄。
- [x] 同時派兩輪，只取消其中一輪；另一輪仍能完成。再驗證 round timeout、shutdown 會撤銷入口並回收容器，已保存的 trace 可讀。

[測試命令、版本與待驗範圍](ACCEPTANCE.md#task-005)
