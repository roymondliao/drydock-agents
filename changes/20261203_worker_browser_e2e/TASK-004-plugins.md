---
id: TASK-004
title: 接入三家原生 browser plugin
status: completed
---

## 接入三家原生 browser plugin

前置任務：001、002、003。[設計細節](LLD.md)

> 本頁保留原版本的交付與驗收紀錄。Host runner 遷移依 [TASK-007](TASK-007-host-runtime.md) 與 [TASK-008](TASK-008-host-acceptance.md) 執行。

## 工作內容

從 TASK-003 的 binding 取得 launcher、inbox 和 replies 路徑。分別在 codex、claude、agy 的 plugins/browser.py 產生權限增量，各家的 adapter 維持一次組裝原生 Command。

[System Design](SYSTEM_DESIGN.md#責任與隔離) · [LLD](LLD.md#固定入口與權限) · [既有程式入口](../../src/drydock_agents/core/adapter.py)

## 驗收條件

- [x] 三家 start、resume 各自測四種 web／browser 組合，核對 argv、settings 與權限摘要。
- [x] Claude browser 規則核准固定入口，保留普通 test_argv 的精確 Bash 核准。Agy 保留 deny 優先並完整比對拒絕追加 launcher 參數；精確入口走無 command allow 的 sandbox 路徑。Codex 驗證有效 execpolicy，拒絕 allow、預設 allow 或無法驗證的策略，並在省略 browser 後還原 scope。
- [x] 三家在原生 profile 的同一 session 執行 A → B → 省略 browser；直接嘗試 shell 與原生檔案工具越界，B 和省略輪都未增加舊 A 的 attempt。[實測與待驗範圍](ACCEPTANCE.md#task-004)
