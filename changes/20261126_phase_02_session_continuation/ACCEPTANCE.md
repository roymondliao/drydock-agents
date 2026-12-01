# Phase 2 驗收

2026-11-28 在 macOS 使用 Claude Code 2.1.332、FastMCP 4.2.6 與 MCP `2026-07-28` 驗證。本機分支以 `main` 的 `f1e4363` 為基準。原生測試沿用核准的本機登入與原生政策，使用獨立的暫存 workspace root 和合成對話。

## 原生實測

| 路徑 | 原生 session ID | Workspace 末段 | 觀察 |
| --- | --- | --- | --- |
| CLI start → CLI resume | `6a990dd5-7ac0-4419-91f4-7cba92c622ba` | `cbf46d5d-8553-40d6-9991-d1a42992822c` | 兩輪退出碼均為 0。追問取回「紙船市集」及 3,000 元預算，提出室內雨備。 |
| MCP start → CLI resume → MCP resume | `c058507a-deea-473c-aebd-ea0f4533a53d` | `6a65c984-456d-46c2-8e8d-2505097a17d4` | 三輪均為 completed，退出碼 0。兩次 MCP Tasks 各有獨立 handle，依 `tasks/get` 交付全文。兩次追問均使用原對話中的方案與預算。 |

兩組首輪都由 Claude 建立 `budget.txt`。後續輪次由驗收程式重讀，內容仍為 `3000`。首輪 `round=1`、要求 web，後續 `round=null`、省略 web 時回到基本工具。原生未知 session UUID 的退出碼是 1，Claude 回報 `No conversation found with session ID`，runner 交付 `session_unavailable` 與核對 profile 的提示。一般受限 shell 的另一筆原生首輪則回報 `authentication_failed`、退出碼 1。

MCP 的首輪 handle 為 `neudov8OEKxdpGKJZDwVox1Sy9JfRCbzJ09-CMQx0oM`，續接 handle 為 `8foi3nARoKzDFgvwudnGdIEBMwFfxAfacgzOlotTPu8`。兩次均由支援 Tasks 的 STDIO wire client 取回。[原生驗收程式](../../tests/integration/session_acceptance.py)

## Reviewer 獨立複驗

- 真實 Codex app-server 呼叫 MCP `resume` 收到 `-32021`，保留 `requiredCapabilities` 與背景執行 `dry-worker resume` 的指引。
- 真實 MCP → CLI → MCP 以兩個隨機代號驗證原生對話脈絡、原 workspace 檔案與每輪授權。
- Fixture 驗證背景 CLI 收到 SIGTERM 後以 143 退出並回收程序，也驗證 MCP `tasks/cancel` 回收程序。

## Fixture 與未驗證項目

Review 修正前，核准的本機環境完整 pytest 共 **53 項通過**，包括 Claude 原生 fixture 與 loopback scoped-rule 測試。Review 的 CLI 回歸測試以 `0600` workspace 重現 `worker_start_failed`。修正後在派工前回傳 `workspace_unavailable`，退出資訊為空，worker 未啟動，原產物仍可讀。本輪 `test_resume.py` 與 `test_cli.py` 共 **28 項通過**。Reviewer 於修正後獨立重跑完整 pytest，**54 項通過**（100.28 秒）。Ruff 0.15.5 的 check 及 format check、ty 0.0.78 的 `check src tests`、`git diff --check` 均通過。

- Fixture 核對每輪原生參數、Unicode 和換行、原 workspace 的保留、原生 ID 缺少或不符、未知 session、登入失敗、相對路徑、遺失或越界 workspace、指向 root 外的連結與私人權限。CLI 與 MCP 的成功全文、警告與失敗診斷已比對。
- Legacy STDIO client 取得 `-32021` 與 `requiredCapabilities`。Fixture 啟動計數證明 MCP 拒絕前未啟動 worker，背景 CLI 替代只執行一次。MCP `tasks/cancel` 及 STDIO EOF 以實際 fixture 子程序驗證回收。
- 主對話自動喚醒及真實外部站點的網路工具行為仍待驗證。Phase 1 的 Tasks 通知限制沿用。Phase 3 的範圍是不同原生對話的並行工作及中斷觀察。

## 重現

```sh
DRY_WORKER_TEST_NATIVE_CLAUDE=1 .venv/bin/python -m pytest -q
uvx ruff@0.15.5 check src tests
uvx ruff@0.15.5 format --check src tests
uvx ty@0.0.78 check src tests
.venv/bin/python tests/integration/session_acceptance.py "/tmp/drydock-phase2-$(uuidgen)"
```

原生驗收 driver 需要 Claude 原生登入。完整 pytest 的既有 scoped-rule 測試需要 127.0.0.1 loopback bind，受限 shell 的該項回報 `Operation not permitted`。
