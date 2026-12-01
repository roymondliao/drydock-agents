---
id: TASK-001
title: "接入 Codex worker"
status: completed
phase: phase-04-host-backend-dispatch
depends_on: []
blocks: []
scope: codex-worker
---

# TASK 001 接入 Codex worker

## Goal

接入 Codex worker。

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

1. 在既有 Codex registry 項目接上 adapter，重用共用 discovery 與套件的模型參考資料。
2. 實作非 Git workspace 的 start、指定原生 ID 的 resume 及 JSONL 結果解析。兩條入口共用同一套逐輪選項與 dry 設定。[Adapter 契約](./LLD.md#codex-worker)

## Files

- `src/drydock_agents/adapters/codex/`
- `src/drydock_agents/adapters/__init__.py`
- `tests/unit/`、`tests/integration/` 與原生輸出 fixtures

## Validation

以各自的原生輸出 fixture 核對完整回覆與 session ID。對已登入的兩個 backend 用同一個「首輪提供限制、次輪引用前文」的任務驗證。[驗收矩陣](./LLD.md#validation-matrix)

## Acceptance criteria

- [x] Claude、Codex 各能從非 Git workspace 完成 start 與 resume。兩輪使用相同的原生 ID 與 cwd，追問能使用前文。覆蓋跨入口及至少一組 host 與 worker 不同的組合。
- [x] 對每個 backend 核對實際工具、檔案與網路邊界、有效模型與 effort，以及設定錯誤、session 失效與程序中斷。記錄 host、CLI 版本、安裝方式與各路徑結果。

## Out of scope

agy worker adapter 見 [TASK-003](./TASK-003-agy-worker.md)。

## Implementation record

Codex adapter 已實作並驗證真實跨入口續接、逐輪 web／effort、診斷與原生串流重連及取消。公開 CLI 另驗證原生 worker SIGKILL、既有產物保留與沒有重送。合成原生沙箱驗證 workspace 內寫入、workspace 外拒絕，以及 loopback 網路拒絕。Claude 權限相關證據沿用早期 phase，驗收範圍見 [驗收紀錄](./ACCEPTANCE.md)。
