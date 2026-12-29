---
id: TASK-005
title: Codex 根對話刪除與結果核對
status: done
depends_on: [TASK-004]
---

## 派工交接

先讀 [派工與交接](LLD.md#派工與交接) 和 [共用介面](LLD.md#共用介面由誰交付)。先檢查 004 列表測試，沿用同一個 CodexCleaner、協定 client、完整樹及假 server。補上 execute，交付可供 007 註冊的 CodexCleaner(executable)。

在 checkout 根目錄執行，回報測試結果與未驗證項目。

```bash
.venv/bin/python -m pytest -q tests/unit/test_codex_cleanup_list.py tests/unit/test_codex_cleanup_delete.py
```

## 實作範圍

在 004 的 `adapters/codex/cleanup.py` 和 `cleanup_protocol.py` 完成 execute，新增 `tests/unit/test_codex_cleanup_delete.py`。依 [Codex 核對流程](LLD.md#codex-本機-app-server) 重列一般及封存記錄、重驗原清單、只刪根 ID，收集回覆和通知，核對剩餘成員。禁止直接改動 rollout 或 SQLite。

## 驗收

- [x] 全過期的 A → B → C 與獨立 D，核准 A 時僅送一次刪除 A。成功後 A 組消失、D 保留。以一組計量，無可靠回收數字顯示未知。
- [x] 確認後新增或封存後代、更新時間、變更關聯、進入使用中及根已消失時，均不對該組送刪除。無關的新過期組不進入執行清單。
- [x] 回覆先於通知、通知缺失、部分成員仍存在、未核准 ID 通知與刪除後失聯均有測試。結果不明只重查一次，不重送，保留先前進度。
- [x] 中斷時先回收 server 再解鎖，取消後不啟動下一組。原生錯誤與聊天內容不出現在摘要。

## 驗收紀錄

見[整合驗收與回歸測試](ACCEPTANCE.md)。
