---
id: TASK-007
title: Codex 專用登入與配對用量
status: blocked
depends_on: [TASK-006]
---

# TASK-007 Codex 專用登入與配對用量

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E3、E4、E5](README.md#驗收條件)

## 起點與交付

[TASK-006](TASK-006-claude.md)。交付 backends/codex.py。沿用 TASK-006 的 doctor、共用 Harbor 執行器與契約測試。Claude 可受阻。無須修改其他家模組。

## 實作範圍

- 交付該家 `init --harness codex` 的一次性 Login Container。只寫專用暫存 profile，驗證新容器可用後再啟用。用量與登入檢查分開。並行 refresh 未通過則限制同來源循序。
- 依 [訂閱放行條件](LLD.md#訂閱放行條件)，由容器內 `dry-worker backends --json` 確認 Drydock 支援 Codex 的 workspace access，不另存版本清單。對齊 codex exec 和 dry-worker 的模型、effort、任務目錄與授權。
- 僅允許評測專用 auth.json 唯讀來源。驗證 ChatGPT 訂閱、私有 tmpfs 更新及下次登入。不得假設 Harbor 上傳到 /tmp 已符合要求。
- 實測並固定 Codex 在 Native 與 Dry 下必要的 `allowed_hosts`（模型 API、token 更新等），依 CLI 版本保存。驗證 allowlist 下兩模式都能完成登入檢查與單輪呼叫，並確認撤銷這次評測登入的方式。
- doctor --harness codex 與 run 共用 [訂閱放行條件](LLD.md#訂閱放行條件)。按模式記錄初次登入、更新、再次啟動與受阻原因。禁止以測試替身成功推定可登入。

## 驗收

- 測錯誤登入類型、失效來源、一般可寫層更新、Drydock 回報不支援 workspace access。輸入已含 cached，驗證不重加。只允許新單輪 session 累計值，無法確認時標缺值。
- 離線測替身通過與受阻兩條路。無密鑰 Docker 另測同一執行路徑的假值隔離及回收。任何一側未通過則兩側均不發送模型請求，報告列原因。
- 僅在正式驗證獲授權且每級檢查通過後，先跑固定 Terminal-Bench 一對，再以相同批次 resume 選 HumanEval 一對。保留兩模式相同 Task 與 Runtime digest、不同容器、實際模型、時間、用量或缺值原因、原題分數。無實測需標 E5 待驗。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked python -m unittest checks.check_codex
```
