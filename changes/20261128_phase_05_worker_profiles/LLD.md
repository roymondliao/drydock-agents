---
id: LLD-20261128-PHASE-05-WORKER-PROFILES
title: "Phase 5｜專用 worker profile Low Level Design"
status: draft
---

# Phase 5｜專用 worker profile Low Level Design

## Contract status

以下是 Phase 5 實作行為。Phase 4 使用日常 profile 的實測保留於[原生驗收紀錄](../20261126_phase_04_host_backend_dispatch/ACCEPTANCE.md)。

## Profile 與原生呼叫

共用 runner 先取得作業系統使用者的家目錄，組成固定的絕對路徑，再由 adapter 建立子程序環境。呼叫端只需指定 backend。即使 host 已設定指向日常 profile 的環境變數，worker 啟動與同一輪的前置查詢都應使用對應的專用目錄。

| Backend | 專用子程序環境 | 必須使用同一 profile 的操作 |
| --- | --- | --- |
| Claude Code | `CLAUDE_CONFIG_DIR` 與 `CLAUDE_SECURESTORAGE_CONFIG_DIR` 均指向 `~/.drydock-agents/claude` | 使用者首次設定、原生 `auth status --json`、`start` 與 `--resume`。保留 safe mode、工具清單與單輪設定。 |
| Codex | `CODEX_HOME=~/.drydock-agents/codex` | 使用者首次設定、原生 MCP 設定列舉、`exec`、`exec resume`。清除繼承的 `CODEX_SQLITE_HOME`，保留原生 `sqlite_home`／`log_dir` 設定與管理政策。核對日常全域 `AGENTS.md` 的載入來源。 |
| agy | `HOME=~/.drydock-agents/agy` | 使用者首次設定、非互動權限查詢、worker 與 `--conversation` 續接。其原生 `.gemini/` 位於專用 HOME 中。 |

表中的 `~` 代表解析前的使用者家目錄。傳給子程序時使用絕對路徑；host、runner 本身及其他同時執行的 worker 各用自己的環境。目錄供同一使用者私用，建立或重複設定時須保留已存在的原生資料。Runner 的工作檔與任務結果循既有流程交付。父目錄與 profile 須為 OS 帳號私用的可存取實體目錄。Runner 不建立這兩層。日常的已知認證、模型和 profile selectors 在子程序環境中過濾，保留原生及外層沙箱政策。

## 設定、派工與失敗行為

1. 提供每個 backend 的首次設定說明，讓使用者在表列環境啟動原生 CLI 登入、選擇需要的預設與權限。使用者只需設定要使用的 backend。原生登入可依 harness 使用系統憑證庫。
2. `start` 或 `resume` 使用同一份 backend profile；每輪獨立套用 web、model 與 effort。使用者自己的 deny 若也適用於 worker，應配置於專用 profile 或由管理政策提供。
3. `backends`／`list_backends` 保持安裝與 adapter 偵測語意。缺少初始化或認證時，背景派工須在進入互動登入前停止，透過共用診斷指出 backend、應使用的專用目錄與原生設定步驟。實作時逐家驗證非互動行為，特別涵蓋 agy 的前置權限查詢。Runner 不以讀取 token 內容判斷登入。Claude 用 `auth status --json`。Codex 原生非互動執行可支援不需要認證的 provider。agy 權限查詢與 stream-json 以 stdin／stdout／stderr 管線跑在獨立程序 session，原生有終端檢查和認證拒絕。重跑方式及版本見 [ACCEPTANCE](./ACCEPTANCE.md)。
4. host 拒絕存取 profile 時回報存取錯誤；指定的舊對話只存在日常 profile 時回報 `session_unavailable`，由 main agent 決定是否另開新任務。避免自動換 profile 或重送 prompt。

## Validation matrix

| 情境 | 可觀察結果 |
| --- | --- |
| CLI 與 MCP | 對每個 backend 用 CLI 首輪記住隨機代號，從支援 Tasks 的 MCP 用原 binding 追問。反向從 MCP 開新任務、CLI 續接；核對完整回覆、原生 ID 與 cwd。 |
| 個人設定隔離 | 以測試用日常 profile 建立無害標記；對照正常載入與 dry worker 的 prompt、工具事件或 hook 產物。另以 worker profile 的有效設定核對其預設與限制。 |
| 並行與失敗 | 同時派工給兩種 backend，核對子程序的 profile；同 backend 各 start 得不同 workspace。模擬未設定、認證失效及外層 host 拒絕存取，確認兩個入口交付可操作的診斷。 |
| 登入與資料 | 自動化以免登入 fixture 驗證未登入情境，不觸發瀏覽器。真實兩輪測試使用已由使用者完成初始化的專用 profile，記錄可觀察結果與尚未驗到的原生限制。 |

[需求與驗收](./README.md) · [設計決策](./DESIGN.md#design-decisions)
