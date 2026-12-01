---
id: DESIGN-20261126-PHASE-01-ISOLATED-RESPONSE
title: "Phase 1｜派出一句話，取回第一份完整回覆 System Design"
status: draft
---

# Phase 1｜派出一句話，取回第一份完整回覆 System Design

## Purpose and scope

從 Codex host 分別經 shell → CLI 與 MCP 派工給 Claude Code。用同一個需發想的問題，在私有空工作目錄內取回 worker 的完整回答。比較兩條入口的完整回覆與原生 harness 回報的環境限制。[介面與驗收細節](./LLD.md)

## Component responsibilities

安裝後，main agent 可從 `dry-worker` CLI 或 MCP 查詢 backend、派工與取得回覆。兩個入口共用內部 runner。共用 discovery 依單一 backend 目錄從 runner 的 PATH 查找 codex、claude、agy，分別回報安裝、已知版本與派工可用性。Phase 1 只派給 Claude。Runner 建立私有 cwd、傳遞原文、管理程序，並回傳完整回覆、workspace 位置與原生 session ID。

## Design decisions

### D001 共用 runner 與受理邊界

兩個入口共用 runner 執行至完成。CLI 由 host 背景執行並監看 stdout、退出碼。MCP 採要求 Tasks capability 的標準背景 start，由 Tasks extension 持有 handle 和結果。支援的 host 取回結果後交給 main agent。檔案由 worker 產生並留在 workspace。

### D002 原生 harness 政策

信任使用者已安裝與設定的 harness。Claude 沿用既有登入、權限及 sandbox，也受外層 host 的限制。Adapter 提供 dry 工具設定，交由 Claude 套用原生政策。`web` 開啟內建網頁工具並預先允許 Bash 的 curl／wget；原生與外層網路政策仍適用。環境觀察屬驗收工作，正式派工直接啟動原生 session。

### D003 Dry 上下文

Dry 模式的目標包含停用會注入上下文的本機 plugins、指令檔及其他自訂內容。Claude adapter 以 `--safe-mode` 停用本機自訂內容與一般 hooks，並保留原生權限及管理政策配置的 hooks。[CLI 選項與權限取捨](./LLD.md#dry-工具原生登入與權限)

## Compatibility and delivery

[需求與驗收條件](./README.md#驗收條件) · [LLD](./LLD.md) · [專案系統設計](../../docs/System-Design.md) · [Dry-Mode Worker](../../docs/Dry-Mode-Worker.md)
