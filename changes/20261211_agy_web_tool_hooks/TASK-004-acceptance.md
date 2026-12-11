---
id: TASK-004
title: 跨入口驗收與使用說明
status: done
depends_on: [TASK-002, TASK-003]
---

## 實作範圍

從可安裝的 wheel 驗收初始化與實際 CLI、MCP 入口，並更新 Dry-Mode-Worker.md、Worker-Profiles.md 的操作方式與舊版升級說明。正式回歸測試放在 tests/。

[低階設計](LLD.md)

## 驗收

- [x] 從 repo 外執行安裝版 dry-worker init，確認套件規則存在、skip login 能補裝；原本的舊 profile 可以重試任務。
- [x] 用 CLI 與 MCP 覆蓋省略、開啟與關閉，核對跨入口 resume 雙向切換及兩個 worker 共用 profile 的並行決策。
- [x] 以暫存 HOME 與本機模型服務驗證 search_web 在關閉時被拒、開啟時到達下一條 deny。確認 read_file 正常，分別記錄另外四個工具是否由該版本提供。
- [x] 記錄測試環境、命令與結果。使用文件要列出診斷補救、手動使用專用 HOME 時的預設行為，以及 hook 執行失敗的保證邊界。

## 驗收紀錄

- **測試環境**：2026-12-11，macOS（`darwin`），Python 3.14.8，原生 `agy 1.5.28`；所有測試皆使用暫存 profile 與暫存目錄，未碰觸真實 `~/.drydock-agents`。
- **安裝版 wheel 驗收（host 於 repo 外以暫存安裝目錄完成）**：
  - 單一安裝版 `dry-worker` CLI entry：對缺少 `hooks.json` 的舊暫存 profile 執行 `start --backend agy`（`web=false`）在送出任務前回報 `configuration_invalid`；執行安裝版 `dry-worker init` 勾選 `agy` 並選擇 `skip` 登入後，確認已安裝的 `hooks.json` 與 wheel 隨附的 `drydock_agents/adapters/agy/hooks.json` 內容一致且通過 `verify_web_hook()`；原本的舊 profile 重試 `start --backend agy` 成功並回報 `request.permissions.web_search == "deny_by_hook"`。
  - 使用 `uv build --offline --wheel --no-build-isolation` 產生 `drydock_agents-0.7.0-py3-none-any.whl`，以 `uv pip install --offline --no-deps --target` 安裝到暫存目錄，沿用專案環境的相依套件。驗收核對執行時匯入套件的實際位置，並將帳號 home 查詢指向測試目錄。另由同一個已安裝入口啟動 MCP stdio，以 `web=false` 派工，再由 CLI 以 `--web` 續接同一 session。wheel 的初始化與跨入口兩個案例均通過。
- **正式跨入口與並行驗收（[test_agy_web_hook_acceptance.py](../../tests/integration/test_agy_web_hook_acceptance.py)）**：
  - `.venv/bin/pytest tests/integration/test_agy_web_hook_acceptance.py -v` -> **2 passed, 1 skipped**（涵蓋舊 profile 經 `dry-worker init` skip login 補裝後重試、MCP `start` 明確 `web=false`/`web=true`、MCP→CLI `resume` 雙向切換與父環境 `DRY_WORKER_WEB` 反向覆寫、兩個共用暫存 `agy` profile 的並行 MCP worker 各自取得 `DRY_WORKER_WEB=0/1` 且全程不改寫 `hooks.json` 與不建立寫入鎖；其餘 CLI `start`/CLI→MCP `resume` 與預檢錯誤路徑已由 TASK-003 的 [test_agy_web_hook_dispatch.py](../../tests/integration/test_agy_web_hook_dispatch.py) 覆蓋）。
- **原生 `agy 1.5.28` 共享暫存 profile 驗收**：
  - `DRY_WORKER_TEST_NATIVE_AGY=1 .venv/bin/pytest tests/integration/test_agy_web_hook_acceptance.py::test_agy_native_shared_profile_web_hook_enforcement -v` -> **1 passed in 0.98s**（與 host 原生驗證結果一致）。
  - 兩個並行原生 `agy 1.5.28` worker 共用同一暫存 profile 與正式 `install_web_hook()` 規則（另加次序在後的 sentinel hook 回傳 `NEXT_POLICY_DENY`），搭配 loopback 模型服務：`web=false` 的 `search_web` 收到產品拒絕訊息 `"Web access is disabled for this Drydock round."`；`web=true` 的 `search_web` 通過 Drydock hook 到達 `NEXT_POLICY_DENY`；兩輪的 `read_file` 均成功讀回測試檔案；`hooks.json` 內容、inode 與 mtime 全程未變。
  - 候選五個工具名稱在 `agy 1.5.28` headless 工具宣告中的狀態：僅 `search_web` 有註冊；`read_url_content`、`open_browser_url`、`read_browser_page`、`browser_subagent` 均未於該版本註冊（僅驗證 matcher 字串規則覆蓋）。
- **文件與檢查**：
  - 已更新 [Dry-Mode-Worker.md](../../docs/Dry-Mode-Worker.md)、[Worker-Profiles.md](../../docs/Worker-Profiles.md) 與 [README.md](README.md)，補齊版本／平台限制（macOS / `agy 1.5.28`）、舊 profile 升級與各類 `configuration_invalid` 診斷補救、手動使用專用 `HOME` 的預設拒絕行為，以及 hook 執行期失敗與外部改檔的保證邊界。
  - `.venv/bin/pytest -q tests/integration/test_agy_web_hook_dispatch.py tests/integration/test_agy_worker.py tests/unit/test_agy.py tests/unit/test_agy_web_hooks.py` 共 54 項通過。最終版 `DRY_WORKER_TEST_NATIVE_AGY=1 .venv/bin/pytest -q tests/integration/test_agy_web_hook_acceptance.py` 三項皆通過。
  - 提交前以 `.venv/bin/pre-commit run` 檢查 TASK-004 的 staged files。
