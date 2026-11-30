---
id: TASK-001
title: "從公開 GitHub repo 安裝與更新三家 host plugin"
status: planned
scope: plugin-distribution
---

# TASK 001 從 GitHub 安裝與更新 Drydock plugin

## Goal

使用者只需為自己使用的 main-agent host 安裝一次 plugin。Claude Code、Codex 與 Antigravity CLI 都能從公開的 `roymondliao/drydock-agents` 依原生流程安裝與更新，省去手動 clone、執行 Python 打包及重建本機 marketplace 的步驟。

## Design references

- [Obsidian Skills 的 GitHub 發布方式](https://github.com/obsidianmd/obsidian-skills)
- [目前的打包器](../../scripts/build_plugin_bundle.py)、[安裝指南](../../plugins/README.md)、[共用派工 skill](../../plugins/drydock-agents/skills/dry-worker/SKILL.md)
- [既有 host 實測與限制](../20261126_phase_04_host_backend_dispatch/ACCEPTANCE.md)

## Implementation

1. 逐一核對三家目標版本的原生 GitHub 安裝與更新入口。將安裝器會讀取的 marketplace 索引、manifest 與 skill納入同一個可發布的 Git revision。可共用的 plugin 內容集中管理，保留各家要求的入口與檔名。
2. 保留一份可編輯的派工 skill。必須複製的檔案由維護者指令同步。CI 在乾淨 checkout 重跑同步並比對內容，也檢查應產生但未追蹤的檔案、相對路徑與版本。若有差異，讓 PR 檢查失敗並顯示修正命令。沿用既有本機 bundle 與 `--cli-only` 工作流程。
3. 更新使用指南，逐家給出首次安裝、更新與確認生效的原生命令。列出 `dry-worker` CLI 的安裝、升級方式，以及如何確認 host 的 PATH 能找到它。說明 plugin 發版版本及相容的 CLI 版本。

## Validation

使用隔離的暫存 host 設定與免登入 fixture。對三家各驗一次乾淨安裝及一次跨版本更新，記錄 harness 版本、來源 revision、命令與結果。用可辨識的 skill 內容變更確認更新後的新 session 載入新版。另用可用的 host 路徑驗證派工與續接，保留既有 MCP Tasks 能力與原生權限限制。若實作 revision 尚未公開，可先透過本機 Git remote 驗證兩版升級，公開 URL 的驗收留到 revision 可讀後另行記錄。

## Acceptance criteria

- [ ] Claude Code、Codex、agy 各自能用文件所列原生入口從公開 repo 安裝與更新。使用者端無需執行打包器。
- [ ] 三家取得派工 skill，選用的 MCP 設定只在 README 提供。更改來源 skill 後，CI 能指出遺漏的同步，完成同步後重跑無差異。
- [ ] 分別記錄安裝、升級、新 session 載入及派工的實際結果。缺少本機 CLI、host 權限或 Tasks 能力時，指南提供相應診斷。

## Out of scope

本任務處理 plugin 發布。Python runner 的自動安裝或自動升級、worker 帳號登入，以及公開商店上架另案決定。
