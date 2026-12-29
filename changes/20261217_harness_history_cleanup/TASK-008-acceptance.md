---
id: TASK-008
title: 跨入口整合驗收與使用說明
status: done
depends_on: [TASK-007]
---

## 派工交接

先讀 [派工與交接](LLD.md#派工與交接) 和 [共用介面](LLD.md#共用介面由誰交付)。以整合後的 CLI 與 MCP 入口執行。下列命令驗收離線部分。原生驗證和 pre-commit 另列實際命令及結果，若 worker 無此執行權限由主派工者補驗。

在 checkout 根目錄執行，回報測試結果與未驗證項目。

```bash
.venv/bin/python -m pytest -q tests/integration/test_cleanup_acceptance.py tests/integration/test_cleanup_cli.py tests/integration/test_cleanup_lock.py tests/integration/test_mcp.py tests/integration/test_worker_profiles.py tests/unit/test_runner.py
```

## 實作範圍

依 [LLD 驗收追蹤](LLD.md#驗收追蹤) 完成跨入口和原生驗證。新增 `tests/integration/test_cleanup_acceptance.py`，把需安裝原生工具的情境與預設離線測試隔離。在本目錄新增 ACCEPTANCE.md 記錄版本、步驟、觀察、未測項與原因。更新 [Worker Profiles](../../docs/Worker-Profiles.md)、[英文 README](../../README.md)、[中文 README](../../README.zh-TW.md)，由主派工者核對後更新本變更的任務狀態。

## 驗收

- [x] 以 [測試帳號 fixture](../../tests/conftest.py) 和隔離 CLI 入口建立三家新舊資料。確認實際路徑位於臨時帳號才可進行刪除驗證。只改 HOME 不足以隔離 Drydock。不得使用既有對話。
- [x] 驗證 dry-run、拒絕、單家、全部、同時兩個 cleanup、確認期間 resume、重跑零候選、部分失敗與 Ctrl+C。核對近期對話仍可續接，以及日常 profile、workspace 和瀏覽器結果不變。
- [x] 以 CLI 和 MCP 的 start、resume 驗證跨程序鎖。無 cleanup 時不呼叫 cleaner。檢查 MCP 工具清單及派工結果 schema 無變動，既有 browser retention 照常運作。
- [x] 重跑 [原生驗證](VALIDATION.md) 的代表情境，測 Claude 共用快照、Codex 封存後代及 agy 近期孫對話。區分原生 CLI、合成資料與完整 Drydock 執行證據。記錄平台、版本與仍未驗證的限制。
- [x] 使用說明列出必填天數、預覽、確認、指定 backend、不可續接與外部程序限制。回歸 CLI、MCP、worker profiles、runner 和新增測試，執行變更檔案的 pre-commit，附上實際命令與結果。

## 驗收紀錄

見[整合驗收與回歸測試](ACCEPTANCE.md)。
