# Phase 2｜讓 review 回到原 worker session

## 目標與依賴

沿用 [Phase 1](../20261126_phase_01_isolated_patch/request.md) 已確認可用的入口與 Claude Code worker。Main agent 針對第一份 patch 提出修改，取得原 worker 的逐條回覆、第二份候選 SHA 與新測試結果。

## 實作順序

1. 完成 `revise(task_id, review)`。Runner 核對輪次與受審 SHA，以 task ID 查回 backend、session ID、worktree、模型及權限，經同一 adapter 指定原生 session 續接。[Review 格式](../../docs/Dry-Mode-Worker.md#review-與-reply-格式)
2. 將 comments 與 ID 交給 worker。保留修正、回答、提出理由或要求釐清的回覆，檢查必要 replies 齊全。修改後由 runner 提交新 SHA，重新執行需求與完整回歸測試。
3. 將檢查失敗後的修正與 review 修訂接到同一個計數器。首輪實作計 0，實際啟動一次修改加 1；同一批 comments 算一次。Runner 對同一 task 的寫入序列化。

## 驗收條件

- [ ] 在首輪對話給一筆未寫入程式碼的測試資訊。第二輪核對 session ID、worktree 與 worker 對該資訊的回覆，確認對話脈絡延續。
- [ ] 對第一份 SHA 提出一則 `must_fix` 和一則 `question`，可依 ID 看到各自的 reply；`git diff <first_sha> <second_sha>` 可看到實際修正。第二輪的 checks 綁定第二份 SHA。
- [ ] 令第一份候選版本的回歸測試失敗，確認修正接回原 session；再送一次 review，累計使用兩次修改。過期的 review 不得觸發新的 worker 寫入。
