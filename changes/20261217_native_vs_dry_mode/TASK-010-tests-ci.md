---
id: TASK-010
title: evaluation 測試目錄、CI 與執行目錄
status: done
depends_on: [TASK-003]
---

# TASK-010 evaluation 測試目錄、CI 與執行目錄

[派工與交接](LLD.md#派工與交接) · [結果保存與重跑](SYSTEM_DESIGN.md#結果保存與重跑) · [驗收 E1](README.md#驗收條件)

## 起點與交付

[TASK-003](TASK-003-terminal.md)。evaluation 是 monorepo 內獨立的 uv 專案，依賴 Harbor，不能放進根目錄的 `tests/`：根專案的環境沒有 Harbor，而且只安裝 Drydock 時不能帶入 Harbor（E1）。目前 evaluation 的測試散在 `checks/` 與專案根目錄的 `smoke.py`、`smoke_harness.py`，也沒有在 CI 上執行。執行資料則散在 `.smoke-leases/` 與 `results/`。本任務把測試整理成 evaluation 自己的 `tests/`，改用 pytest 執行，在 CI 新增 evaluation 的測試 job，並把執行資料統一到 `evaluation/.eval-run/`。排在 S1（[TASK-004](TASK-004-claude.md)）之前，之後各任務的測試直接寫在新位置。

只搬位置、接上 CI、加上跨 checkout 的 Docker 檢查，並把失敗 trial 的保留範圍縮小為執行出問題者，其餘測試內容與行為不變。

## 實作範圍

- 目錄結構：

  ```
  evaluation/tests/
  ├── unit/        # 離線、不需要 Docker 與網路，CI 執行
  └── fixtures/    # 替身 CLI 等測試輔助檔
  ```

- `checks/check_<name>.py` 改名為 `tests/unit/test_<name>.py`，內容維持 unittest 寫法，由 pytest 執行。
- `smoke.py` 改寫為 `tests/unit/test_smoke.py`，驗證內容不變（Harbor AgentFactory → DryModeAgent → `dry-worker` CLI → 替身 → 題目檔案與 usage 16/3/7）。非同步部分用 `unittest.IsolatedAsyncioTestCase`，不另加 pytest-asyncio。
- `smoke_harness.py` 移到 `tests/fixtures/fake_claude.py`，更新 `agent.py` fixture 模式的預設路徑與所有引用。
- `checks/probe_isolation.py` 目前沒有任何引用，邊界檢查已由 `sandbox/boundary.py` 負責。確認無用後刪除；仍有用途時移到 `sandbox/` 並說明用途。
- evaluation 的 `pyproject.toml` 加入 pytest 開發依賴與 `[tool.pytest.ini_options] testpaths = ["tests"]`。依賴與 `uv.lock` 的變更需要網路，由 reviewer 在派工前完成。
- 根目錄 `pyproject.toml` 的 pytest 設定加 `testpaths = ["tests"]`，避免根目錄執行 `pytest` 時收集到 `evaluation/tests/` 而因缺少 Harbor 失敗。
- `.pre-commit-config.yaml` 的 `name-tests-test` 排除 `evaluation/tests/fixtures/` 下的輔助檔。
- `.github/workflows/ci.yml` 新增 evaluation job：`uv sync --locked`（根專案，fixture 模式會用根目錄的 `.venv` 與 `tests/fixtures/cli_entry.py`）、`uv sync --locked --directory evaluation`，再執行 evaluation 的 pytest。設定 `LITELLM_LOCAL_MODEL_COST_MAP=True`，不需要 Docker、網路模型或登入。
- 需要 Docker 的檢查（`smoke --docker`、`--boundary`、故障反例）不進 CI，維持手動指令。
- 執行目錄統一為 `evaluation/.eval-run/`（`0700`），配置依 [結果保存與重跑](SYSTEM_DESIGN.md#結果保存與重跑)：
  - `.smoke-leases/` 的租約、trial 暫存、保留的失敗 trial、邊界紀錄分別移到 `leases/`、`trials/`、`retained-trials/`、`boundary/`。
  - 現有 JSON 批次資料由 `results/<campaign>/` 移到 `.eval-run/results/<campaign>/`，之後由 SQLite `evaluation.db` 取代。
  - 路徑由同一個常數取得，測試可指向暫存目錄。`evaluation/.gitignore` 改為忽略 `/.eval-run/`，移除 `/.smoke-leases/` 與 `/results/`。
  - `~/.drydock-eval/` 只放登入資料，程式不得在該處寫入結果、日誌或租約。
- 保留範圍改為只留執行出問題的 trial：Harbor 例外、agent 出錯或逾時、取消、驗收未產生 reward。驗收正常完成者不論 reward 是 1、0 或部分分數，都在掃描後刪除。
- 預約前查詢 Docker 是否有帶 evaluation 標籤的容器（不論來自哪個 checkout），有則回報 `Capacity unavailable or cleanup pending`，不派工。
- 同步更新 `evaluation/README.md`、[LLD 的測試慣例](LLD.md#派工與交接)，以及 TASK-004 至 009 的測試指令。

## 驗收

- 原有 63 項測試全數保留並通過，另加 `test_smoke.py` 與新的 Docker 標籤檢查測試。
- 根目錄 `uv run pytest -q` 的收集數與搬移前相同，不包含 `evaluation/tests/`。
- `checks/`、`smoke.py`、`smoke_harness.py` 已不存在，repo 內沒有殘留引用。
- 程式與文件不再引用 `.smoke-leases/`、`results/<campaign>/` 或 `~/.drydock-eval/results/`。離線測試涵蓋：已有帶 evaluation 標籤的容器時不派工。
- 離線測試涵蓋保留判斷：reward 1、reward 0、部分分數皆不保留；Harbor 例外、逾時、取消、缺 reward 皆保留。
- Docker 重播一次 `polyglot-c-py` 接線配對、替身配對（reward 0）與 error 反例：前兩者不保留，error 反例保留在 `.eval-run/retained-trials/`，`--recover` 正常。
- pre-commit 通過。CI 的 evaluation job 在 PR 上實際執行通過（需 push 後才能驗證，未 push 前列為待驗）。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked pytest -q
```

## Review 後驗證紀錄

2026-12-26 Reviewer 重播：

- 離線：`uv run --locked --offline pytest -q` 為 `66 passed`（原 63 項加接線、Docker 標籤、保留判斷三項）。根目錄 `pytest --collect-only` 為 1241，與搬移前相同。
- Docker（Runtime `ef2dbe53…`，`polyglot-c-py`）：接線配對 reward 1 與替身配對 reward 0 皆未保留；error 反例保留於 `.eval-run/retained-trials/<trial>/`（`0700`）並印出路徑；`--recover` 清除租約、不動保留目錄。另建一個帶 `drydock.smoke` 標籤的停止容器模擬其他 checkout，接線配對回報 `Capacity unavailable or cleanup pending` 且未留下租約。
- 待驗：CI 的 evaluation job 需 push 後在 PR 上確認。
