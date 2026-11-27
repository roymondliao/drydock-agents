---
id: FEATURE-20261126-OPTIONAL-PATCH-WORKFLOW
title: "選用案例｜從專案副本交付可審查的 patch"
status: planned
created: 2026-11-26
depends_on: []
related_features: [FEATURE-20261126-PHASE-01-ISOLATED-RESPONSE]
scope:
  - project-workspace
  - verify-candidate
  - review-and-close
---

# 選用案例｜從專案副本交付可審查的 patch

## 需求目標

這個呼叫端示範如何用通用 worker 修改 parser 並驗證結果。它可另行排程；核心 Phase 1–4 各自以普通任務驗收。工程流程透過受控的 workspace 配置提供專案副本，沿用 runner 的 workspace 與 session 能力，權限由原生 harness 與 host 管理。Git 資源及測試紀錄由工程流程持有。

## 文件與閱讀順序

| 文件 | 責任 | 狀態 |
| --- | --- | --- |
| [README](./README.md) | 需求、範圍、整體驗收與 task 相依關係 | planned |
| [System Design](./DESIGN.md) | 系統邊界與元件責任 | draft |
| [LLD](./LLD.md) | 介面、執行流程與驗證契約 | draft |
| `TASK-*.md` | 各項實作、檔案範圍與驗收 | planned |

## 功能需求

1. 選用 repo 時，從開發分支已提交的 HEAD 建立私有 worktree，記錄 base SHA 和目標分支，隔開共用 Git metadata。先問 parser 如何處理空字串，確認只取回完整回答。即使之後要求 worker 寫檔，該輪也在取得回覆時完成。
2. 呼叫端明確要求驗證時，核對 task、當前輪次與工作區，序列化寫入並固定候選 commit。首次無差異時回報 `no_patch`；已受理的驗證有獨立 ID、執行時限與結果。Main agent 從當輪已收到的 worker 回覆取得全文。
3. 參照 base 版本聲明的完整測試入口，在候選 SHA 的乾淨 checkout 上執行呼叫端指定的需求案例及原有完整回歸套件。兩者皆通過才送審；完整套件已涵蓋需求案例時可共用報告。各次獨立執行均從乾淨版本起跑，沿用任務的檔案與網路政策。保存 SHA、實際指令、完成狀態、退出碼、輸出與失敗案例。
4. 工程 review 綁定 round 與 SHA，透過通用續接入口送回原 session。由 main agent 決定補答、再驗證或交接；新 worker 從交接 SHA 接手並保留原基準。核准與 merge、discard 各由呼叫端明確發起。

## 設計決策與實作任務

| Task | 交付範圍 | 前置依賴 | 狀態 |
| --- | --- | --- | --- |
| [TASK-001](./TASK-001-project-workspace.md) | 準備隔離專案副本 | 無 | planned |
| [TASK-002](./TASK-002-verify-candidate.md) | 顯式驗證候選版本 | TASK-001 | planned |
| [TASK-003](./TASK-003-review-and-close.md) | 審查版本與明確收尾 | TASK-002 | planned |

```mermaid
flowchart LR
    T1["TASK 001 準備隔離專案副本"]
    T2["TASK 002 顯式驗證候選版本"]
    T3["TASK 003 審查版本與明確收尾"]
    T1 --> T2
    T2 --> T3
```

## 驗收條件

- [ ] 原 checkout 的未提交工作保持完整，`git diff <base_commit> <review_commit>` 可見實作與測試修改。提供 repo 或產生差異時，只有顯式驗證才會建立候選快照並啟動測試。
- [ ] 需求案例通過而既有案例失敗時回報 `checks_failed`；無測試入口、缺少必要案例或套件未跑完時列出未完成原因。驗證子行程對 workspace 外的直接路徑、父目錄、symlink 及網路均受任務政策限制。
- [ ] 依 comment ID 取回修訂回覆。只有再驗證過且經 main agent 核准的指定版本可合併。核對過期 review、未提交修改、核准後候選變動、目標分支前進及合併衝突，保留可恢復的工作。discard 只清理該 task 的 Git 資源。

## Delivery evidence

待驗收。
