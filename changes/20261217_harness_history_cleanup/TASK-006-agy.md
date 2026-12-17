---
id: TASK-006
title: agy 對話列表解析與指定主 ID 清理
status: done
depends_on: [TASK-001, TASK-002]
---

## 派工交接

先讀 [派工與交接](LLD.md#派工與交接) 和 [共用介面](LLD.md#共用介面由誰交付)。使用 001 的 Cleaner 契約與 002 的 apply_profile。交付 AgyCleaner(executable)。測試在本模組建立命令替身，不修改共用 registry。

在 checkout 根目錄執行，回報測試結果與未驗證項目。

```bash
.venv/bin/python -m pytest -q tests/unit/test_agy_cleanup.py
```

## 實作範圍

新增 `src/drydock_agents/adapters/agy/cleanup.py` 與 `tests/unit/test_agy_cleanup.py`。用 [LLD 的命令順序](LLD.md#agy-原生列表與清理) 實作 clean 規則預覽、完整 list、指定 ID 預覽、確認後刪除及重列。以[合成父子資料驗證](VALIDATION.md#agy-指定主-id-的連帶刪除)建立離線輸出樣本。正式程式不讀寫 agy 的 SQLite。

## 驗收

- [x] 檢查 argv、專用 HOME、環境過濾與 UTC。涵蓋零筆、單層、巢狀、多組及含 UUID 或控制字元的標題。完整 ID 精準關聯，整樹容量不重複計算。
- [x] 驗證分鐘區間跨界、修改時間不明、忙碌、清單缺行、ID 截短或重複、未知格式與計數不符。不完整清單不能當成零筆成功。
- [x] 孫對話近期更新或指定 ID 預覽出現未核准成員時跳過整組。即使等待時規則預覽增加候選，也不擴大原清單。
- [x] 只送 `clean --yes <完整主 ID>` 一次，不傳天數或逐個刪子項。核對原生回報和剩餘 ID，測非零退出、部分成功、逾時與不明結果。

## 驗收紀錄

見[整合驗收與回歸測試](ACCEPTANCE.md)。
