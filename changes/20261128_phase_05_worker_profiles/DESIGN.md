---
id: DESIGN-20261128-PHASE-05-WORKER-PROFILES
title: "Phase 5｜專用 worker profile System Design"
status: draft
---

# Phase 5｜專用 worker profile System Design

## Purpose and scope

把 worker 的個人設定來源從日常 harness 移到使用者層級的專用目錄。首輪問題、交付內容與追問方式沿用[現有 runner 契約](../../docs/System-Design.md)。

## Component responsibilities

| 層次 | 生命週期與責任 |
| --- | --- |
| 使用者與原生 harness | 首次在專用環境設定登入、模型與權限。憑證儲存、更新與原生 session 由 harness 管理。 |
| 共用 runner 與 adapter | Runner 依 backend 解析 profile；adapter 將它傳給該 backend 的子程序，套用每輪 dry 與工具設定。CLI、MCP 共用這條路徑。 |
| Workspace 與 main agent | 每次新派工建立私有 cwd。Main agent 持有續接的三個欄位，選擇追問、結束或另開任務。 |

## Design decisions

### D001 每位使用者、每個 backend 一份 profile

目錄位於使用者家目錄下，獨立於 repo 與 runner 的 workspace root。首次設定後保留原生狀態，供不同 repo、CLI 程序與 MCP 服務重用。日常 profile 內的個人權限規則也屬於隔離範圍；首次設定指引應說明如何在 worker profile 設定必要的限制。

### D002 由原生 CLI 完成登入

首次設定是使用者明確執行的互動操作。dry-worker 不收取 API key、複製認證或建立自己的登入資料庫。日常派工、設定查詢與續接走非互動路徑。Runner 不全域切換 HOME，以便並行派工維持正確環境。

### D003 以實際載入結果判斷隔離範圍

專用 profile 處理個人設定來源。既有 adapter 的逐輪工具控制仍有作用；workspace 指令、組織政策、內建工具及原生 OS 認證儲存各自驗證。例如 agy 的內建搜尋在 Phase 4 仍可用，不能僅依目錄位置推論它已停用。[Phase 4 原生驗收](../20261126_phase_04_host_backend_dispatch/ACCEPTANCE.md#agy-worker)

### D004 共用啟用清單

CLI 的 `init` 用鍵盤多選。已有磁碟清單時可完成並離開、設定選中的 backend，或明確停用選中的 backend。設定成功後加入清單，停用保留專用 profile 與原生 session。選擇 `skip` 可保存清單並略過授權，例如專用 Codex profile 使用免登入 provider。更新以磁碟上最新清單為基礎套用增減。CLI 與 MCP 派工共用同一份 OS 使用者清單。個別程序可用 env 覆寫派工，檔案來源在每次查詢或派工時讀取最新選擇。安裝狀態、啟用選擇與認證狀態分別由 discovery、共用設定及原生 harness 決定。[TASK-004](./TASK-004-init-and-enabled-backends.md)

## Compatibility and delivery

使用既有 CLI、MCP Tasks 與原生 sandbox。Phase 4 的 host 權限限制另行追蹤。切換前建立的 session 若無法從新 profile 確認，沿用既有失效續接診斷。[LLD](./LLD.md) · [驗收條件](./README.md#驗收條件)
