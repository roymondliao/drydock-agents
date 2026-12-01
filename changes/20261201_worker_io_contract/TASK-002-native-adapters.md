---
id: TASK-002
title: 原生 schema 接線與三家結果解析
status: implemented
depends_on: [TASK-001]
---

## Goal

以相同契約完成 Claude、Codex、agy 的首輪及續接，保留原生權限與 session。[LLD §3、§4](LLD.md)

## Implementation

- 對三家的 start/resume 記錄具代表性的原生終態，確認 schema 參數位置、候選答案的實際欄位及型別，據以撰寫 adapter fixtures。
- 使用 Core 產生的 schema；覆蓋 Codex schema 檔生命週期、Claude 結構化欄位及 agy 驗證 ID 後送入 prompt。保留重連 warnings。
- 以明確原生證據分類 execution_failed。補足 API 與 harness 啟動失敗、只有 stderr、無終態等案例，淘汰會誤導使用者的廣泛關鍵字。

## Acceptance criteria

- [x] 三家 adapter 在 start/resume 皆使用固定 schema；相同 fixture 答案均交回同一 Core 驗證。
- [x] 正常、程序 crash、逾時與取消均能回收測試程序和臨時 schema 檔。
- [x] 原生驗收列出三家各兩種呼叫與設定限制。若受環境、帳號或原生政策阻擋，記錄最後成功步驟與實際錯誤，保留待驗。

Claude、Codex 與 agy 的原生 loopback 案例均已通過。agy 1.5.20 的終態以 `result.structured_output` 為優先，已驗證 CLI → MCP 續接。[驗收紀錄](ACCEPTANCE.md#agy-原生跨入口驗收)
