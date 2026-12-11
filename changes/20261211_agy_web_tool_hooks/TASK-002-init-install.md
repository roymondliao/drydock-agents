---
id: TASK-002
title: 在 dry-worker init 安裝 hook
status: planned
depends_on: [TASK-001]
---

## 實作範圍

串接 initialize_backend()，在選好 agy profile 後、詢問原生登入前安裝。依 LLD 實作私有檔案、並行互斥、原子發布、衝突與診斷。

[低階設計](LLD.md)

## 驗收

- [ ] 新舊 profile 均可在 skip login 時安裝。重跑一致設定時不寫檔；既有其他群組、登入與對話資料保持完整。
- [ ] 兩個 init 同時執行只產生一個受管群組。模擬外部編輯、發布前失敗、同名衝突及損壞 JSON，驗證不覆蓋已偵測的變更。
- [ ] 只選其他 backend、停用 worker 或未選 agy 時不安裝；安裝失敗時不保存本次待啟用的 backend 清單。
