---
id: TASK-002
title: Skill 與長期文件的文字
status: done
depends_on: [TASK-001]
---

## 目標

Skill 明確定義 worker 負責什麼、可以執行什麼、可以給予什麼；Skill 與 reference 不再要求 main agent 查看結果裡沒有的資料，並補上 `warnings` 與 `usage` 的說明；`docs/Dry-Mode-Worker.md` 記錄 Codex 的原生限制與新的警告行為。對應 [README](README.md#總表) 的 S-1 到 S-4 與 W-1、W-2、W-4、W-5、W-6。

排在 TASK-001 之後，因為文件描述的警告行為由 TASK-001 實作。

## 實作

每一項都是把 LLD 的「原文」整段換成「新文」，文字照抄，不要改寫或調整措辭。

1. 依 [LLD §5.1](LLD.md#51-skillmd) 修改 `plugins/drydock-agents/skills/dry-worker/SKILL.md`，兩處。
2. 依 [LLD §5.2](LLD.md#52-referencemcpmd) 修改 `plugins/drydock-agents/skills/dry-worker/reference/mcp.md`，三處。
3. 依 [LLD §5.3](LLD.md#53-referenceclimd) 修改 `plugins/drydock-agents/skills/dry-worker/reference/cli.md`，三處。
4. 依 [LLD §6](LLD.md#6-docsdry-mode-workermd) 在 `docs/Dry-Mode-Worker.md` 的 Codex 段落加上兩個項目。

本任務不修改任何程式與測試。

## 驗收條件

- [ ] 變更的檔案只有上述四個。
- [ ] `grep -rn -i -E "tool output|tool results" plugins/drydock-agents/skills/dry-worker` 沒有結果。
- [ ] `uv run pytest tests/integration/test_mcp_skills.py -q` 通過。
- [ ] 不要 commit，不要執行 pre-commit；回報變更檔案清單與測試結果，交給 review（見 [README 的流程](README.md#流程)）。

LLD 的原文在目標檔案中找不到、或出現不只一次時，停下來回報確切位置，不要自行調整。
