# Phase 3｜重啟後續接任務，修改用盡時交接

## 目標與依賴

以 [Phase 2](../20261126_phase_02_session_review/request.md) 的兩輪任務為基礎，證明同一 backend 同時處理多個 task 時，runner 重啟後仍能正確分派 review。當原 worker 已用完三次修改，由 main agent 指派下一位 worker 接手。

## 實作順序

1. 在 repo 外持久化 task、session 綁定、Git 基準、當輪 SHA、權限、修改次數與待處理 comments。原子更新狀態並防止不同入口對同一 task 同時寫入。重啟後核對行程與 worktree，再回報可恢復的狀態。
2. 處理 session 失效與執行中斷。保存現有 commit、工作區、checks 和已知錯誤，讓 main agent 能區分已完成與結果未明的操作。
3. 組出交接資料：任務書與完成標準、最新候選 SHA 與 checks、已完成事項、未解 comments、卡點和接手第一步。定稿如何在派工入口指定來源 task。新 task 記錄來源、以新原生 session 從交接 SHA 繼續，保留原始基準供完整審查。[交接契約](../../docs/System-Design.md#三次修改後的-worker-交接)

## 驗收條件

- [ ] 同 backend 啟動兩個任務，在第一輪完成後重啟 runner，反序送出 review。兩個 worker 各自取得正確的對話與 worktree，重送同一份 review 只執行一次。
- [ ] 令其中一個 session 失效，該 task 回報 `session_unavailable` 且可取回 patch；另一個 task 仍可續接。
- [ ] 混用 verify 失敗與 review 退回，共啟動三次修改。第三次通過且獲核准者仍可完成；第三次仍需修改者產生 handoff。由 main agent 選擇接手者，確認新 worker 只靠交接資料就能定位下一步，原 worker 不會收到第 4 次修訂。
