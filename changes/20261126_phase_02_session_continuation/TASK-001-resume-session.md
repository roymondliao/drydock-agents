---
id: TASK-001
title: "從 CLI 續接原生 session"
status: completed
phase: phase-02-session-continuation
depends_on: []
blocks: [TASK-002]
scope: resume-session
---

# TASK 001 從 CLI 續接原生 session

## Goal

從 CLI 續接原生 session。

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

1. 定義共用續接請求，沿用 start 的偵測、執行、時限、診斷與回收。加入既有私有 workspace 的驗證路徑。
2. Claude adapter 重用同一套 dry 參數，以原 cwd 和 `--resume <session_id>` 啟動。核對原生結果的 session ID。
3. CLI 新增 `resume`，從 stdin 讀取追問，沿用 stdout、stderr、退出碼與背景程序行為。

## Files

- `src/drydock_agents/core/` 的 schemas、runner、workspace、adapter 與 errors
- `src/drydock_agents/adapters/claude/`
- `src/drydock_agents/interfaces/cli.py`
- `tests/unit/`、`tests/integration/`

## Validation

用 fixture 核對參數、結果欄位與錯誤分類。在可用的原生 Claude 登入環境執行兩次獨立 CLI 呼叫，以只在首輪提過的限制驗證對話脈絡。[驗收矩陣](./LLD.md#validation-matrix)

## Acceptance criteria

- [x] CLI 以原生 session ID 與原 workspace 完成追問，取得引用前文的全文。兩輪均已回收 worker，原檔案可讀。
- [x] 省略 web、model 或 effort 時套用本輪預設。明確指定時只傳本輪授權及覆寫。
- [x] 首輪 JSON 的 `round` 維持 1。續接回傳原 session ID 與 workspace，`round` 為 null。
- [x] 失效或不符的 session ID、不可用的 workspace 與登入失敗分別回報診斷及下一步。失敗時保留可取得的輸出與既有成果。

## Out of scope

MCP 入口由 TASK-002 交付。並行對話與交接由 Phase 3 驗收。

## Implementation record

完整的原生與 fixture 證據、重現指令及尚未驗證項目見[驗收紀錄](./ACCEPTANCE.md)。
