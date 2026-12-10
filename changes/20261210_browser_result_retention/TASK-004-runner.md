---
id: TASK-004
title: Runner、CLI 與 MCP 整合
status: planned
depends_on: [TASK-002, TASK-003]
---

## 實作範圍

在成功進入 BrowserRound 後排程單次 task；管理 root 對應的 task、停止旗標與在途批次。CLI dispatch 的 finally 與 MCP 既有 shutdown 接入相同停止操作，不把掃描放進 worker 名額或 worker deadline。

[低階設計與任務依賴](LLD.md)

## 驗收

- [ ] 一般派工、準備失敗與單純啟動 server 均無掃描。成功的 start/resume 會觸發；同 root 的重疊呼叫不堆積 task。
- [ ] 用同步事件暫停背景批次，觀察 MCP 已回傳本輪結果；CLI 收尾停止新批次，釋放目前的 I/O 後即可取得 EOF 與退出碼。
- [ ] 取消與重複 shutdown 皆能結束，不會在執行緒仍使用 fd 時解鎖。清理發生例外時 stdout、stderr、工具通知與 worker 結果沒有額外訊息。
