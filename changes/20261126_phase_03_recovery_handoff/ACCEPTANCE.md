# Phase 3 驗收

Phase 3 分支以 Phase 2 本機 commit `617e6a6` 為基準。驗收沿用既有 CLI、required MCP Tasks、Runner 及 Claude adapter。執行行為與公開介面無須修改。

## 原生 Claude

2026-11-28 在核准的 macOS 本機執行環境使用 Claude Code 2.1.332、FastMCP 4.2.6 與支援 `2026-07-28` 的 STDIO Tasks client。測試使用合成訊息及獨立的暫存 workspace root。

| 呼叫 | 原生 session ID | Workspace 末段 | 結果 |
| --- | --- | --- | --- |
| A，活動規劃 | `d70ca46f-e4b9-4d17-9d41-83a6c2eaf63a` | `482da151-8c73-436c-a1a9-c676c1402a6d` | 先派工。B 交付時仍為 `working`。A 取回全文，續接回覆 `PLAN-85c5b206`。 |
| B，邀請文字 | `7bd91e53-1a14-4444-bd13-516fca0cb37e` | `968378b8-a305-4e28-92e7-5ebe6d9f2c5a` | 後派工、先交付。續接回覆 `INVITE-37e4d767`。 |
| 接手者，一般 start | `638915e3-48a7-4d4f-999a-612744e3f343` | `78b40f8a-c4db-464d-b449-b0931f123041` | Main agent 從 B 的全文取出代號並送入新問題。新對話回傳含該代號的雨天邀請，B 的 `evidence.txt` 內容維持原樣。 |

A、B 的 start 與 resume 共有四個不同的協定 handle。各輪以原 handle 取得全文；兩個 resume 僅回覆自己首輪提供的代號。待原生呼叫全部交付後終止閒置 MCP runner，STDIO 確認 EOF。新服務以三個舊 handle 查詢均收到 `-32602`，三個既有 workspace 保持原樣。以不存在的 UUID 模擬 A 綁定無法查回，得到 `session_unavailable`。另以 B 的原三個欄位明確 resume，成功取回原代號與綁定。[原生驗收 driver](../../tests/integration/recovery_acceptance.py)

## Fixture

核准的本機環境全套 pytest 共 **58 項通過**，包含 Claude 原生 fixture 及既有 loopback 測試。Phase 3 的四個整合案例皆通過。Ruff 0.15.5、ty 0.0.78、`name-tests-test` 與 `git diff --check` 均通過。

- 在 A worker 準備完成後以測試閘門控制順序。B 結果先交付，A 仍為 `working`，解除閘門後才取得 A 結果。兩個對話各自續接，交接後 A 仍可追問。刪除 A 的 fixture 原生 session 標記後，A 回報 `session_unavailable`，B 仍可續接。
- Worker 寫下 `crash-note.txt` 後以 7 退出。CLI host 取得程序退出碼 1，MCP host 依該輪 handle 讀取結構化結果。兩份結果有 `status=failed`、`exit_code=7` 及診斷與修正提示，已寫檔案獨立可讀。Phase 1 的 SIGKILL 及部分輸出測試亦納入全套回歸。
- 以 SIGKILL 終止正在等待 worker 的 CLI runner，host 取得訊號 9 且無 stdout 結果。以 SIGKILL 終止正在執行下一輪的 MCP runner，host 看到 EOF 且未收到該輪答案。新 MCP 服務的舊 handle 查詢回 `-32602`。Fixture 啟動計數顯示兩次中斷均無自動重送，MCP 只在呼叫端明確提供已知綁定後再派工，並續接原對話。Fixture 的啟動計數、閘門及自清理訊號均只供測試。
- 呼叫端在 runner 突然退出時觀察到的是程序退出或 EOF。該輪未交付的答案與原生 worker 的終態仍未知。原生測試只終止閒置服務，在途 SIGKILL 由有界 fixture 驗證。未重新驗證 Codex app-server 或其他 host 的主對話呈現。

[整合測試](../../tests/integration/test_recovery.py)

## 重現

```sh
.venv/bin/python -m pytest -q tests/integration/test_recovery.py
DRY_WORKER_TEST_NATIVE_CLAUDE=1 .venv/bin/python -m pytest -q
uvx ruff@0.15.5 check src tests
uvx ruff@0.15.5 format --check src tests
uvx ty@0.0.78 check src tests
.venv/bin/python tests/integration/recovery_acceptance.py "/tmp/drydock-phase3-$(uuidgen)"
```

原生 driver 沿用已登入的 Claude。全套測試中的既有 scoped-rule fixture 需要 loopback。
