---
id: TASK-001
title: "安裝後從兩個入口發現 backend"
status: completed
phase: phase-01-isolated-response
depends_on: []
blocks: [TASK-002, TASK-005]
scope: backend-discovery
---

# TASK 001 安裝後從兩個入口發現 backend

## Goal

從安裝環境查到可派的 backend

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

接通套件安裝、CLI／STDIO 入口、以共用邏輯和單一 backend 目錄探測 runner PATH，並打包 adapter 資源。

## Files

- `pyproject.toml`
- `uv.lock`
- `src/drydock_agents/interfaces/`
- `src/drydock_agents/core/discovery.py`
- `src/drydock_agents/adapters/claude/`

## Validation

由兩個入口比對可用 CLI 與錯誤回報。

## Acceptance criteria

- [x] 啟用 uv_build 套件安裝，同步 Python 版本範圍與 lockfile，將 pre-commit 移至 dev 群組。接通 `dry-worker` 與既有 `drydock-agents` 別名，打包集中管理的 `adapters/models.toml` 與 Claude dry 設定。
- [x] 在原始碼目錄外執行 `dry-worker --help`、`dry-worker backends --json`，再以 `dry-worker mcp` 啟動 STDIO server，呼叫 `list_backends()`。兩個入口各依 runner 自己的 PATH 回報 codex、claude、agy 的絕對路徑、已知版本、安裝及 Phase 1 派工狀態。
- [x] 實際讀取已安裝套件的模型快照。模擬 CLI 缺席、版本探測失敗及缺少 adapter，核對安裝、版本與派工三者分開回報。Claude 版本未知時仍可派工。

## Out of scope

原生 session 的追問與結束屬於 Phase 2。

## Implementation record

已從原始碼目錄外驗證 wheel 安裝、兩個 CLI 命令、STDIO backend 偵測及套件內資源。測試涵蓋 CLI 缺席、版本未知與缺少 adapter，也驗證版本未知的 Claude 可派工。[驗收紀錄](./ACCEPTANCE.md#現版驗收與重現) · [偵測測試](../../tests/unit/test_discovery.py)
