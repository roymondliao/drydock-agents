---
id: DESIGN-20261126-PHASE-04-HOST-BACKEND-DISPATCH
title: "Phase 4｜在不同 host 派工給可用的 backend System Design"
status: draft
---

# Phase 4｜在不同 host 派工給可用的 backend System Design

## Purpose and scope

讓 Claude Code、Codex 與 agy host 安裝共用派工 skill。加入 Codex worker adapter，讓 main agent 可以選擇 Claude Code 或 Codex worker，透過同一組操作取得回覆與續接。[Plugin 發行方式](../../docs/Dry-Mode-Worker.md#在-main-agent-安裝派工-skill)

## Component responsibilities

提供三個 host 的原生 plugin 封裝與安裝資料。Codex 走共用 discovery。Adapter 提供原生模型與 effort 參數、dry 工具請求、完整輸出解析及指定 session 續接。沿用前面切片的私有 cwd、原生權限邊界、任務與驗收素材。agy worker adapter 排在 v1.1。

## Design decisions

### D001 host 與 backend 選擇

各 host 的 plugin 使用共用派工 skill，Claude Code 與 Codex adapter 對接相同 runner。

逐 host 記錄真正可用的入口。Skills over MCP 保持為選用實驗。

## Compatibility and delivery

[需求與驗收條件](./README.md#驗收條件) · [LLD](./LLD.md) · [專案系統設計](../../docs/System-Design.md) · [Dry-Mode Worker](../../docs/Dry-Mode-Worker.md)
