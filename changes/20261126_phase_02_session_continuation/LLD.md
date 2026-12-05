---
id: LLD-20261126-PHASE-02-SESSION-CONTINUATION
title: "Phase 2｜在原生 session 追問 Low Level Design"
status: draft
---

# Phase 2｜在原生 session 追問 Low Level Design

## Contract status

本文件定義 CLI 與 MCP `resume`。首輪沿用 [Phase 1 的 start 與結果格式](../20261126_phase_01_isolated_response/LLD.md)。本階段支援的 worker backend 為 Claude。

## 續接介面

| 輸入 | CLI | MCP | 語意 |
| --- | --- | --- | --- |
| 下一則訊息 | UTF-8 stdin | `task` | 必填的非空白文字，原文傳給 worker。 |
| 續接資訊 | `--backend`、`--session-id`、`--workspace` | `backend`、`session_id`、`workspace` | 三者必填，從同一次先前結果取得。Claude 使用完整原生 session UUID，workspace 使用回傳的絕對路徑。 |
| 模型與 effort | `--model`、`--effort` | `model`、`effort` | 各自選填。只將本輪明確指定的值傳給 harness，省略時由 Claude 決定。 |
| 網路與時限 | `--web`、`--timeout-s` | `web`、`timeout_s` | web 預設 false。時限預設 900 秒，接受 900 + 300 × n 秒，n 為非負整數。均只作用於本輪。 |

CLI 的 `start --json` 或 MCP 的終態結果都包含續接資訊。例如在 shell 中將上輪結果的三個值分別存為變數後，送出追問：

```sh
printf '%s' '第二個做法遇到下雨，可以怎麼調整？' |
  dry-worker resume --backend "$backend" --session-id "$session_id" --workspace "$workspace" --json
```

CLI 預設輸出完整回答，`--json` 輸出結構化結果。MCP 的 `resume` 採用 `TaskConfig(mode="required")`。Host 取得新 `taskId` 後即可繼續工作，在背景依 `pollIntervalMs` 呼叫 `tasks/get`，將本輪結果送回 main agent。已取得 handle 的 host 應跟進該次呼叫，避免重複送出同一句追問。

Main agent 必須傳回同一次結果中的綁定資料。Runner 驗證 workspace 與回傳的 session ID，原生對話查找由 Claude 處理。[Claude CLI 續接參數](https://code.claude.com/docs/en/cli-reference)

## Session lifecycle

1. CLI 與 MCP 共用輸入驗證與 Runner 執行路徑。沿用 start 的 backend discovery、併行上限與遞迴防護。
2. Start 建立私有目錄，resume 開啟既有目錄。續接時檢查 workspace 絕對路徑解析後位於所設定 root 的直接子目錄，並核對 root 與目標均為目前使用者擁有的私有目錄。目錄遺失、連結導向 root 外或權限不符時，在啟動 worker 前回報錯誤。
3. Claude adapter 重用 start 的命令組裝，在原 cwd 加入 `--resume <session_id>`，將新訊息送入 stdin。每輪都套用 `--safe-mode`、基本工具與 `Edit(/**)` 工作目錄授權。只有本輪明確開啟 web 才加入 WebFetch、WebSearch 及 Bash 的 curl／wget 允許規則。原生權限與 host 限制持續適用。
4. Runner 核對成功結果回傳的原生 ID 與請求相符，交付 `TaskResult` 的完整文字、workspace、可取得的用量、警告、錯誤與退出資訊。保留 start 的 `round: 1` 相容性。Phase 2 的 resume 結果使用 `round: null` 表示原生對話的累計輪次未知；呼叫端只需持有這次的結果即可再追問。（2026-12-05 已移除 `round` 欄位：start 固定為 1、resume 固定為 null，不提供呼叫端未知的資訊。見 `changes/20261205_fix_agy_worker_round_issues/BUG-005-resume-result-round-null.md`。）
5. 每輪沿用既有子程序回收流程。停止追問後，main agent 可直接使用回答或開啟工作檔案。執行中需要中止時，MCP 使用標準 `tasks/cancel`，背景 CLI 接受 SIGTERM。

## 診斷與交付

| 情境 | main agent 收到的結果及下一步 |
| --- | --- |
| 欄位格式錯誤、backend 不可派工 | 沿用 `invalid_input` 或 `backend_unavailable`，指出應更正的欄位或可用 backend。 |
| 原 workspace 不可用 | `workspace_unavailable` 說明原因，提示確認原路徑、root 或擁有者。保留既有檔案，避免誤用新 cwd。 |
| Claude 找不到指定對話 | `session_unavailable` 說明無法續接，提示核對原 ID 與 Claude profile。由 main agent 決定是否另派新任務並提供必要脈絡。 |
| 成功格式的原生輸出缺 ID，或回傳了不同的 ID | 保留可取得的文字並回報 `session_unavailable`，訊息指出缺少或不符的 ID，結果的 `session_id` 回傳 null 以免誤續接。只有相符的結果才算成功續接。 |
| 登入失敗、逾時、工具遭拒 | 沿用 Phase 1 的專屬診斷、remedy 與 warnings，保留可確認的退出事實。 |
| MCP client 缺少 Tasks 能力 | 保留協定錯誤 `-32021` 與 `data.requiredCapabilities`。訊息明示本輪尚未啟動。允許替代入口時，以同一組參數走背景 CLI `resume`；MCP 專項驗證則記錄拒絕結果。 |

CLI 沿用 Phase 1 退出碼，完成為 0，worker 執行失敗或逾時為 1，輸入或派工前拒絕按既有 CLI 診斷路徑回傳 2。Workspace 檢查屬 Runner 本輪準備階段，失敗時交付失敗的本輪結果。MCP 的能力拒絕發生在 Runner 受理前。

## Validation matrix

| 案例 | 可觀察的結果 |
| --- | --- |
| CLI start → CLI resume | 首輪給預算限制，次輪只提「第二個做法」與雨備。第二輪回答引用正確方案及限制，兩次原生 ID 與 cwd 相同，原工作檔案可讀，兩個程序均已退出。 |
| 每輪設定 | 首輪指定 web，次輪省略時回到基本工具與 workspace 編輯權限。另驗證續接可明確開啟 web，省略 model／effort 時命令不傳覆寫參數。 |
| MCP start → CLI resume → MCP resume | 在同一份原生設定與 workspace root 下跨入口追問。兩次 MCP 呼叫各有不同 handle，可分別取得全文；CLI 直接取得自己的結果，三輪使用同一原生 ID 與 cwd。 |
| 缺少 Tasks 能力 | Legacy client 嘗試 MCP resume 得到 `-32021`，啟動次數為零。允許 fallback 時用 CLI resume 只執行一次該輪。 |
| 失敗與工作檔案 | 分別以不存在的原生 ID、遺失或超出 root 的 cwd、登入失敗驗證不同診斷。以 fixture 核對原生回傳 ID 不符時無成功續接，既有成果保留，沒有自動改派。 |

[實測、重現指令與未驗證項目](./ACCEPTANCE.md)
