---
id: DESIGN-20261126-OPTIONAL-PATCH-WORKFLOW
title: "選用案例｜從專案副本交付可審查的 patch System Design"
status: draft
---

# 選用案例｜從專案副本交付可審查的 patch System Design

## Purpose and scope

這個呼叫端示範如何用通用 worker 修改 parser 並驗證結果。它可另行排程；核心 Phase 1–4 各自以普通任務驗收。工程流程透過受控的 workspace 配置提供專案副本，沿用 runner 的 workspace 與 session 能力，權限由原生 harness 與 host 管理。Git 資源及測試紀錄由工程流程持有。

## Component responsibilities

1. 選用 repo 時，從開發分支已提交的 HEAD 建立私有 worktree，記錄 base SHA 和目標分支，隔開共用 Git metadata。先問 parser 如何處理空字串，確認只取回完整回答。即使之後要求 worker 寫檔，該輪也在取得回覆時完成。
2. 呼叫端明確要求驗證時，核對 task、當前輪次與工作區，序列化寫入並固定候選 commit。首次無差異時回報 `no_patch`；已受理的驗證有獨立 ID、執行時限與結果。Main agent 從當輪已收到的 worker 回覆取得全文。
3. 參照 base 版本聲明的完整測試入口，在候選 SHA 的乾淨 checkout 上執行呼叫端指定的需求案例及原有完整回歸套件。兩者皆通過才送審；完整套件已涵蓋需求案例時可共用報告。各次獨立執行均從乾淨版本起跑，沿用任務的檔案與網路政策。保存 SHA、實際指令、完成狀態、退出碼、輸出與失敗案例。
4. 工程 review 綁定 round 與 SHA，透過通用續接入口送回原 session。由 main agent 決定補答、再驗證或交接；新 worker 從交接 SHA 接手並保留原基準。核准與 merge、discard 各由呼叫端明確發起。

## Design decisions

### D001 派工與工程驗證

Worker 回覆後交還呼叫端，工程流程按明確請求固定候選版本並驗證。

核准與 Git 收尾綁定到指定候選版本，原始工作與工程驗證各自可查。

## Compatibility and delivery

[需求與驗收條件](./README.md#驗收條件) · [LLD](./LLD.md) · [專案系統設計](../../docs/System-Design.md) · [Dry-Mode Worker](../../docs/Dry-Mode-Worker.md)
