---
id: TASK-005
title: "透過 init 或 config 設定每個 worker 的 model 與 effort"
status: implemented
phase: phase-05-worker-profiles
depends_on: [TASK-004]
---

# TASK 005 每個 worker 的 model 與 effort 預設值

## Goal

使用者可在 `dry-worker init` 選填每個 backend 的模型與推理強度，或直接編輯同一份 OS 帳號設定。CLI 與 MCP 派工讀取同一份偏好，原生 profile 保留為各欄位最後的預設來源。

## Design references

[共用啟用清單與 init](./TASK-004-init-and-enabled-backends.md) · [Worker profile 指南](../../docs/Worker-Profiles.md) · [現行派工 skill](../../plugins/drydock-agents/skills/dry-worker/SKILL.md)

## Implementation

`~/.drydock-agents/config.toml` 沿用既有路徑。以下是可直接手動編輯的完整範例：

```toml
enabled_backends = ["claude", "codex", "agy"]

[backends.claude]
model = "claude-sonnet-4-6"
effort = "medium"

[backends.codex]
effort = "high"
```

1. 初次啟用或重新設定 worker 時提供選填入口。使用者可略過、保留既有值、修改其中一欄，或明確清除某欄的 Drydock 偏好。清除後從 TOML 移除該欄。不要把模型快照當成白名單；最終支援情況由原生 CLI 判定。
2. 共用 Runner 在每次 start 與 resume 受理時，對 model、effort 各自套用「本輪明確值 → 該 backend 的 config → 原生預設」。落到原生預設時省略對應的 CLI 參數。明確值只影響本輪，不回寫。長駐 MCP 下一輪讀到手動修改，在途 worker 保留受理時的值。
3. 擴充現有鎖定與原子更新。CLI 啟用、停用、MCP 首次選擇都要保留既有 backend 偏好；只變更本次確定要改的欄位。取消或失敗保留原檔；並行操作鎖內重讀再合併。維持無檔案、舊格式、全部停用的既有語意。`DRY_WORKER_BACKENDS` 只覆寫啟用清單。格式錯誤時指出檔案與欄位。
4. Skill 指示 main agent 僅傳本輪明確要求的選項。更新使用指南及與新契約衝突的設計說明，區分 Drydock 偏好與 harness 專用 profile。沿用原生登入、權限與 sandbox。

## 選單資料來源

`init` 從已安裝套件的 [models.toml](../../src/drydock_agents/adapters/models.toml) 讀取各 backend 的模型與等級。用方向鍵與 Enter 先選 model，再選其 reasoning level，也可略過、保留既有值、選原生預設或以 Ctrl+C 取消。更換模型時，只有列在新 model 下的既有 effort 可保留。`effort_unknown_models` 與已知空陣列各有標示。無指定 model 時可只設 effort，候選為該 backend 快照的等級聯集，實際支援依原生 model。

確認後保存到 `~/.drydock-agents/config.toml`。以 `tomllib` 解析，在目錄鎖內合併後原子替換，保留無關資料值。保存可以重新排版或移除註解。可直接編輯檔案設定快照外的值，派工照常讀取。

## Validation and acceptance criteria

- [x] 用隔離 PTY 從實際模型清單選取並保存 model 與相容 effort，覆蓋切換模型、未知能力、空陣列、effort-only、原生預設與取消。核對已安裝 wheel 的模型清單。

- [x] 暫存帳號的 init／PTY 覆蓋首次略過、僅改一欄、恢復原生預設、取消與失敗保留上一份清單及偏好。
- [x] 透過公開 CLI 與 MCP fixture 查驗實際傳入 harness 的參數。覆蓋 start、resume、逐欄混合來源、沒有偏好時省略參數，以及手改後長駐 server 下一輪生效。
- [x] 舊設定檔、停用再啟用、MCP 首次保存、環境覆寫、並行修改不同欄位均有回歸保障。
- [x] 更新本階段驗收紀錄，附可重跑的測試、pre-commit 結果及未驗項目。自動測試使用隔離 fixture，不修改實際帳號或啟動登入。

[TASK-005 驗收紀錄與重跑命令](./ACCEPTANCE.md#task-005-worker-模型與推理強度預設)。待獨立 review。
