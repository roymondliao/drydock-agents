---
id: TASK-002
title: Profile 隔離與派工互斥
status: done
depends_on: [TASK-001]
---

## 派工交接

先讀 [派工與交接](LLD.md#派工與交接) 和 [共用介面](LLD.md#共用介面由誰交付)。先核對 001 的 ProfileHandle 與 ProfileAccess。交付 AccountProfiles、shared 和 apply_profile，以 001 協調器加假 cleaner 測試鎖，不依賴 007 的 CLI。

在 checkout 根目錄執行，回報測試結果與未驗證項目。

```bash
.venv/bin/python -m pytest -q tests/unit/test_profile_lock.py tests/integration/test_cleanup_lock.py tests/unit/test_runner.py tests/integration/test_worker_profiles.py tests/integration/test_browser_retention_runner.py
```

## 實作範圍

修改 [profiles.py](../../src/drydock_agents/core/profiles.py)、[runner.py](../../src/drydock_agents/core/runner.py)，新增 `core/profile_lock.py`。依 [LLD 的鎖順序](LLD.md#profile-與派工互斥) 提供已驗證的 ProfileHandle、共用命令環境及鎖 context manager，接入 001。既有派工仍使用原本的 select_profile 與 profile_command，cleanup 不建 TaskResult。

共享鎖在版本查詢之前進入 Runner 的 AsyncExitStack，獨占鎖只在確認後逐家取得。共用目錄 fd，不建立清理排程或背景掃描。以不同程序測試，避免僅用同一描述符重複 flock。

## 驗收

- [x] 新增 `tests/unit/test_profile_lock.py` 及 `tests/integration/test_cleanup_lock.py`。測不存在、非私有、符號連結、取鎖前後替換目錄。失敗時不建立目錄、不回退至日常設定。
- [x] 注入日常 HOME、CODEX_HOME、CODEX_SQLITE_HOME、XDG 與 agy 覆寫，檢查子程序只採用既有隔離規則。派工與清理都覆蓋。
- [x] 兩個 worker 可同時持共享鎖。同 backend 的清理遇忙立即跳過，不影響其他家。兩個清理互斥，等待確認時 resume 可進入。
- [x] 驗證等待共享鎖期間事件迴圈可前進、任務可取消與逾時。一般和 browser 派工在原生程序回收後才解鎖，持鎖程序結束後可重新取得鎖。
- [x] 回歸既有 `tests/unit/test_runner.py`、`tests/integration/test_worker_profiles.py`、`tests/integration/test_browser_retention_runner.py`。

## 驗收紀錄

見[整合驗收與回歸測試](ACCEPTANCE.md)。
