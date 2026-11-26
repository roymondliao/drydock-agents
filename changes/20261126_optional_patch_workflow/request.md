# 選用案例｜從專案副本交付可審查的 patch

這個呼叫端示範如何用通用 worker 修改 parser 並驗證結果。它可另行排程；核心 Phase 1–4 各自以普通任務驗收。工程流程透過受控的 workspace 配置提供專案副本，沿用 runner 的隔離與 session 能力。Git 資源及測試紀錄由工程流程持有。

## 從問題到 patch

1. 選用 repo 時，從開發分支已提交的 HEAD 建立私有 worktree，記錄 base SHA 和目標分支，隔開共用 Git metadata。先問 parser 如何處理空字串，確認只取回完整回答。即使之後要求 worker 寫檔，該輪也在取得回覆時完成。
2. 呼叫端明確要求驗證時，核對 task、當前輪次與工作區，序列化寫入並固定候選 commit。首次無差異時回報 `no_patch`；已受理的驗證有獨立 ID、執行時限與結果。以原 task ID 仍能查詢當輪全文。
3. 參照 base 版本聲明的完整測試入口，在候選 SHA 的乾淨 checkout 上執行呼叫端指定的需求案例及原有完整回歸套件。兩者皆通過才送審；完整套件已涵蓋需求案例時可共用報告。各次獨立執行均從乾淨版本起跑，沿用任務的檔案與網路政策。保存 SHA、實際指令、完成狀態、退出碼、輸出與失敗案例。
4. 工程 review 綁定 round 與 SHA，透過通用續接入口送回原 session。由 main agent 決定補答、再驗證或交接；新 worker 從交接 SHA 接手並保留原基準。核准與 merge、discard 各由呼叫端明確發起。

## 驗收條件

- [ ] 原 checkout 的未提交工作保持完整，`git diff <base_commit> <review_commit>` 可見實作與測試修改。提供 repo 或產生差異時，只有顯式驗證才會建立候選快照並啟動測試。
- [ ] 需求案例通過而既有案例失敗時回報 `checks_failed`；無測試入口、缺少必要案例或套件未跑完時列出未完成原因。驗證子行程對 workspace 外的直接路徑、父目錄、symlink 及網路均受任務政策限制。
- [ ] 依 comment ID 取回修訂回覆。只有再驗證過且經 main agent 核准的指定版本可合併。核對過期 review、未提交修改、核准後候選變動、目標分支前進及合併衝突，保留可恢復的工作。discard 只清理該 task 的 Git 資源。

## Review 與 Reply 格式

工程任務的 review 和 reply 使用以下 schema，透過 MCP 工具參數或 CLI 的 stdin 傳 JSON，不寫檔。工程流程把 review 轉成 markdown 給 worker 看，再用各家原生的結構化輸出取回 reply。

### Review（main agent 填）

```json
{
  "round": 1,
  "review_commit": "4b1d9c3f80ac7216e5d023b4c7023e9d2a60f781",
  "verdict": "changes_requested",
  "summary": "整體結構符合 LLD，有兩處需要修正",
  "comments": [
    {
      "id": "c1",
      "severity": "must_fix",
      "location": { "file": "src/auth/jwt.py", "line_start": 42, "line_end": 48 },
      "body": "refresh token 沒有檢查是否已撤銷",
      "ref": "LLD 3.4"
    },
    {
      "id": "c2",
      "severity": "question",
      "body": "為什麼不用現有的 TokenStore？"
    }
  ]
}
```

| 欄位 | 規則 |
| --- | --- |
| `round`、`review_commit` | 填入本次審查所依據的輪次與完整 SHA。工程流程核對兩者，避免將舊 review 套到新修改 |
| `verdict` | `changes_requested` 或 `approved`；`approved` 時 `comments` 可以是空的 |
| `id` | 跨輪固定，沒解決的 comment 沿用原本的 id |
| `severity` | `must_fix` 不解決就不能 approve；`should_fix` 應該修但可討論；`suggestion` 由 worker 決定；`question` 一定要回答 |
| `location` | 選填，針對整體的 comment 可以不填 |
| `ref` | 選填，指向 PRD 或設計文件的章節 |

### Reply（worker 回）

```json
{
  "round": 1,
  "replies": [
    { "id": "c1", "status": "fixed", "note": "加入 revoked_at 檢查" },
    { "id": "c2", "status": "answered", "note": "TokenStore 不支援 TTL，見 store.py:20" }
  ]
}
```

| status | 意思 |
| --- | --- |
| `fixed` | 已修正 |
| `declined` | 不修，`note` 必填理由。允許反駁，避免 worker 照單全收地改壞 code |
| `answered` | 回答了 `question` |
| `needs_clarification` | comment 本身不清楚，需要 main agent 說明 |

在這個 patch review 流程中，工程流程比對 comment ID 與 reply ID，回報缺少回覆的項目，並附上實測結果和 diff。是否需要補答或再修改，由 main agent 決定。

工程 review 的 MCP 參數與 CLI 輸入共用同一份 schema。
