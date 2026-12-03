---
id: TASK-004
title: 接入三家原生 browser plugin
status: pending
---

## 接入三家原生 browser plugin

前置任務：001、002、003。[設計細節](LLD.md)

## 工作內容

從 TASK-003 的 binding 取得 launcher、inbox 和 replies 路徑。分別在 codex、claude、agy 的 plugins/browser.py 產生權限增量，各家的 adapter 維持一次組裝原生 Command。

[System Design](SYSTEM_DESIGN.md#責任與隔離) · [LLD](LLD.md#固定入口與權限) · [既有程式入口](../../src/drydock_agents/core/adapter.py)

## 驗收條件

- [ ] 比較 start、resume 各自的四種組合：基本派工、只有 web、只有 browser、兩者都開。檢查實際 argv、settings 及權限摘要。
- [ ] Claude 的 browser 模式核准本輪 launcher，普通 test_argv 的精確 Bash 核准也要回歸；Agy 的完整匹配及既有 deny 優先順序要有斷言；Codex 在下一輪省略 browser 後要還原 scope。
- [ ] 在三家原生 sandbox 呼叫本輪入口、試著替換參數，並在下一輪嘗試使用舊入口。記錄實際結果及 Core 接受的 attempt 數；無法提供有效權限的組合回報具體原因。
