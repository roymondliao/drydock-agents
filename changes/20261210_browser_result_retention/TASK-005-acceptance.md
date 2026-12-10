---
id: TASK-005
title: 跨入口與異常中止驗收
status: planned
depends_on: [TASK-004]
---

## 實作範圍

使用臨時 profile、兩個 worktree 與獨立的 runner 程序跑外部入口。沿用 tests/integration/test_browser_runtime.py、test_browser_contract.py 和 CLI/MCP fixtures；注入控制點取代真實等待 7 天或 14 天。

[低階設計與任務依賴](LLD.md)

## 驗收

- [ ] 兩個 repo 同時透過 CLI/MCP 啟用 browser，只有一方掃描；驗證普通 worker 名額和結果不受影響。
- [ ] 終止 runner 並讓受管群組繼續寫檔，掃描保留結果。群組消失後只記首次觀察，滿 14 天才刪除。
- [ ] 比較未到期、刪除成功與失敗的 CLI 輸出、EOF、退出碼及 MCP 回應；測試 MCP shutdown、CLI 取消與下次呼叫重試。
- [ ] 紀錄實際執行的測試命令與結果，涵蓋現有瀏覽器契約、原生通道與 runner 測試。以大量小檔案驗證批次預算和取消點，記錄單次在途 I/O 對 CLI 收尾的影響。
