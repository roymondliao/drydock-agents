# Phase 1｜在隔離的 workspace 產生第一份可審查的 patch

## 目標與開工條件

需求已足以開工。由 Codex main agent 指派一個小任務給 Claude Code worker，最後能以兩個本機 commit SHA 檢視通過驗證的修改。這個 PoC 要回答：從 Codex 的 shell 或 MCP 入口啟動時，哪些路徑能同時維持模型連線、dry 工具設定與 workspace 隔離？[元件與時序](../../docs/Dry-Mode-Worker.md#元件關係圖)

準備一個已切到開發分支的測試 repo、可用的 Claude Code 登入環境與 Codex host。建議測試任務用「修正解析器對空字串的行為」：repo 原有套件覆蓋一般輸入，任務書寫明空字串的預期結果。另在原 checkout 放一筆未提交修改，在相鄰 repo 放一個可辨識的測試檔。

## 實作順序

本階段先按[專案目錄結構](../../docs/System-Design.md#專案目錄結構)建立 Python 套件與 Claude Code adapter。依[套件與執行環境](../../docs/System-Design.md#實作套件與執行環境)接通安裝入口，從安裝後的環境確認 `import drydock_agents`、`dry-worker --help` 以及讀取隨附的 `models.toml` 都能成功。

1. **從入口找到可派的 worker。** 建立可從 Python 匯入的 runner，讓 `dry-worker` CLI 與 MCP 共用 discovery 和 `start`。依 runner 的環境偵測 `codex`、`claude`、`agy` 的路徑、版本及對應 adapter。此 slice 先串通 Claude Code。依設定解析 model、effort；無法使用時回報 backend、原因與可採取的修正。
2. **從 HEAD 派工。** 受理時記錄當前開發分支與 `base_commit`，建立獨立 worktree。驗證 dry config、sandbox 和任務網路設定後才交付任務書。Worker 可讀寫整個 worktree 的 codebase，能跨實作與測試目錄修改。保存原生 session ID 供下一階段續接。
3. **固定候選版本並測試。** Runner 建立本機 `review_commit`，在對應 SHA 的乾淨 worktree 執行需求測試與原有完整回歸套件。從基準版本辨識 repo 標準測試入口；派工方只提供預期行為。記錄 SHA、測試入口、輸出與完成狀態，兩項都通過才進入 `in_review`。[驗證與送審契約](../../docs/System-Design.md#patch-核准與合併)
4. **走兩條真實入口。** 用同一測試 repo、同一任務分別經 Codex shell → CLI、Codex host → MCP 派工。MCP 先回傳可查詢的 task ID，再用 `get` 取得結果。記錄各路徑的版本、有效工具、權限與結果，供 Phase 2 選擇可用入口。

## 驗收條件

- [ ] 至少一條入口取得第一份 patch。用 `git diff <base_commit> <review_commit>` 可見實作與測試修改，原 checkout 的未提交修改仍留在原處。兩條入口各有可重現的結果，若某條受限，記錄失敗步驟與原因。
- [ ] Worker 與驗證子行程能讀寫 workspace 內的專案檔案；相鄰 repo 的測試檔經直接路徑、父目錄或 symlink 均無法讀寫。確認 worker 有效工具清單符合 dry 設定。無法強制隔離的路徑在交付任務書前回報。
- [ ] 以同一測試端點驗證 `web=false` 與 `web=true` 的網頁工具及 shell 連線行為；模型在兩種模式皆可呼叫，`verify` 沿用任務的 workspace 與網路政策。
- [ ] 建立一個反例：空字串案例通過，但既有一般輸入案例失敗。結果須為 `checks_failed` 並指出失敗案例。無法辨識或跑完整套測試時，結果顯示未完成與原因。
- [ ] 驗證 `get` 預設等 300 秒、結果提早可回傳，查詢到期仍可用同一 ID 查詢。單輪含驗證預設 900 秒；1200 秒有效，600 與 1000 秒在受理前回報設定錯誤。記錄實際 MCP host 能否完成 300 秒等待。[時間規格](../../docs/System-Design.md#等待與執行時限)

公開 `cancel` 的行為仍待定。Phase 1 可以透過執行逾時與查詢到期兩個案例，分別驗證子行程清理與持續執行。
