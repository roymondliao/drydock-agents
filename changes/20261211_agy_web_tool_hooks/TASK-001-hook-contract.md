---
id: TASK-001
title: 套件規則與唯讀比對
status: planned
depends_on: []
---

## 實作範圍

在 agy adapter 放入 hooks.json，從套件資源載入單一受管群組。建立供 init 與派工共用的嚴格比對及唯讀驗證操作，為 Web hook 建立獨立的已驗證版本與平台判定。

[低階設計](LLD.md)

## 驗收

- [ ] 對五個完整工具名稱、一般工具及相似前後綴驗證 matcher。執行資源中真正的 handler，核對 1、0、缺值及非法值的 JSON 與退出碼。
- [ ] 用臨時 profile 測缺檔、無效 JSON、重複鍵、同名變更、停用、符號連結與其他群組。唯讀操作不改動原檔。
- [ ] 覆蓋 macOS / 1.5.28 及未驗證的版本或平台，確認 browser 與 workspace access 的既有能力判定未受影響。
