# 重構各 harness 的 adapter 目錄

狀態：已完成。驗證指令、結果與跳過項目見 [TASK-005](TASK-005-integration.md)。

## 需求

重構前三家 adapter 已共用 Runner 契約。Claude Code 在組命令時同時處理工具、工作目錄和 Bash 規則，Agy 把權限查詢、雙向串流與結果解析都放在套件入口。這次重構為每家 harness 統一逐輪功能的接線位置。[現有系統設計](../../docs/System-Design.md) · [Adapter 契約](../../src/drydock_agents/core/adapter.py)

1. 統一基本派工、workspace 授權、輸出解析與可選功能的模組位置。套件入口繼續匯出原有 adapter 類別。
2. 將現有 web 行為抽成各 harness 的內部 plugin，涵蓋啟用及停用時的原生設定、權限回報及警告。
3. 以現有 CLI、MCP、session、profile 和發行套件行為作為相容性驗收基準。每個 backend 可獨立遷移及回退。
4. 本次交付目錄與 web 遷移。後續 browser plugin、固定測試入口及隔離 runner 由 [Browser E2E 需求](../20261203_worker_browser_e2e/README.md) 交付。

## 設計與交付順序

[System design](SYSTEM_DESIGN.md) 定義模組邊界與執行流程。[LLD](LLD.md) 定義搬移位置、組合方式與相容性驗證。

| 任務 | 交付 | 前置 |
| --- | --- | --- |
| [TASK-001](TASK-001-baseline.md) | 建立重構前的驗收基準 | — |
| [TASK-002](TASK-002-codex.md) | Codex adapter 與 web plugin | 001 |
| [TASK-003](TASK-003-claude.md) | Claude Code adapter、workspace 規則與 web plugin | 001 |
| [TASK-004](TASK-004-agy.md) | Agy 權限、串流、結果與 web plugin | 001 |
| [TASK-005](TASK-005-integration.md) | 跨入口及套件驗收、更新架構文件 | 002、003、004 |
