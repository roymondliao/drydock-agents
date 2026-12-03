---
id: TASK-007
title: 將 Core browser runner 改為逐輪 host 子程序
status: completed
---

## 將 Core browser runner 改為逐輪 host 子程序

沿用 BrowserRound、request.sh、BrowserBinding 和三家 adapter 的固定入口。依 [LLD](LLD.md#host-執行與產物) 替換 Docker 執行端與準備檢查，移除僅供容器使用的程式與測試。共用 CLI／MCP 的結果與失敗語意見 [LLD](LLD.md#輸入與輸出)。

- [x] 使用 PATH 指令與 worktree 相對執行檔各跑一次，核對 cwd、含空白的 argv、專案依賴及環境。未啟動 Docker 且未設映像時能執行。
- [x] 經 launcher 觸發一次失敗、修改後重跑通過，檢查兩筆紀錄、日誌尾端與產物；無效輸入、重送、多餘參數及跨輪請求沿用原協定。
- [x] 測試啟動錯誤、取消、逾時、啟動期間取消與殘留子程序。並行執行的另一輪及既有 host 服務可繼續運作。

[驗收命令及實測範圍](ACCEPTANCE.md#task-007)
