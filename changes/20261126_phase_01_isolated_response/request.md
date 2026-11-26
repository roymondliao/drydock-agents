# Phase 1｜派出一句話，取回第一份完整回覆

從 Codex host 分別經 shell → CLI 與 MCP 派工給 Claude Code。用同一個需發想的問題，在私有空工作目錄內取回 worker 的完整回答。比較兩條入口能否同時維持模型連線、dry 工具清單與檔案隔離。[介面與驗收細節](./low-level-design.md)

## 實作範圍

安裝後，main agent 可從 `dry-worker` CLI 或 MCP 查詢 backend、派工與取得回覆。兩個入口共用內部 runner。從 runner 的環境辨識 codex、claude、agy 路徑、版本及 adapter 相容性，先實作 Claude adapter。選擇模型與 effort、建立 workspace、驗證有效工具與權限後才傳送原始訊息。保存首輪回覆與 session 綁定。

## 驗收條件

- [ ] 從安裝環境執行 `dry-worker --help`，啟動 MCP server 並呼叫 `list_backends`，確認 adapter 可讀取內附的 `models.toml`。不可用的 backend 回報原因與可採取的修正。
- [ ] 使用同一問題「社區迎新活動有哪些做法？」測兩條真實入口。至少一條在非 Git 目錄取得全文，記錄兩條路徑的 host、版本、有效工具、權限與結果。受限的入口在派工前指出無法強制的邊界。
- [ ] Worker 能在 workspace 內讀寫測試檔；原生工具及 shell 經直接路徑、父目錄或 symlink 都無法讀寫外部測試檔。worker 寫檔後仍以完整回覆結束。
- [ ] 兩種 web 設定均可呼叫模型。在同一受控端點核對網頁工具和 shell 的對外請求與指定政策一致。
- [ ] MCP 先回可查詢的 task ID。結果提早備妥立即回傳，查詢到期可用同一 ID 重查。驗證 get 預設 300 秒、執行預設 900 秒及逾時子行程回收，用一筆超過 300 秒的任務記錄 main agent 取得 ID 的時間、實際 host 等待行為及協商資訊；再由 CLI 持相同 ID 取回同一結果。Tasks extension 的相容性比較屬選用實驗。[測試步驟](./low-level-design.md#真實-host-的等待與協定測試)
