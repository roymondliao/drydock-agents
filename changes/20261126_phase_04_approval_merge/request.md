# Phase 4｜核准指定 SHA、合併與 v1 整合

## 目標與依賴

承接 [Phase 3](../20261126_phase_03_recovery_handoff/request.md) 的一般與交接任務，讓 main agent 核准確切的受審版本並收尾。用 Codex worker 重跑相同流程，並驗收三個 main-agent host 的原生 plugin 安裝路徑。

## 實作順序

1. 將 `approved` 綁定 task、round 與通過兩類測試的 `review_commit`。實作 `close(merge)` 與 `close(discard)`，記錄實際結果，清理 task 擁有的資源。實作前定稿目標分支前進時的行為；目前建議保留 patch，讓 main agent 決定如何整合、重驗與重審。[核准與合併](../../docs/System-Design.md#patch-核准與合併)
2. 接上 Codex adapter 的 dry config、模型與 effort 驗證、原生 session 續接與輸出解析。沿用相同 runner 與測試 repo，重跑前面三個切片的關鍵案例。
3. 將共用派工 skill 打包為 Claude Code、Codex、agy 的原生 plugin。在每個 host 的新 session 確認能發現 backend、指派小任務並取回結果。agy 在 v1 的驗收角色為派工 host，agy worker adapter 屬 v1.1。[Plugin 發行方式](../../docs/Dry-Mode-Worker.md#在-main-agent-安裝派工-skill)

## 驗收條件

- [ ] 候選版本 A 修訂成 B 後，針對 A 的核准會被拒絕。只有通過需求與完整回歸測試、且經核准的 B 能合併；原 checkout 的未提交工作得以保留。
- [ ] 用兩個來自同一基準的 task 驗證目標分支前進的情況，記錄結果與可恢復的 patch。另驗證 discard 後目標分支內容維持原狀。
- [ ] Claude Code 與 Codex worker 均能完成首次派工、同 session 修訂及核准收尾，且錯誤的模型或 effort 會回報具體原因。
- [ ] 各 host 經原生 plugin 發出任務；worker 的有效工具與上下文符合 dry 設定。保留安裝步驟、CLI 版本、測試結果與 SHA，供 v1 發行驗收。
