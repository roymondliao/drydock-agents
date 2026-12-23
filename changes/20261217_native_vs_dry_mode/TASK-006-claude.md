---
id: TASK-006
title: Claude Code 訂閱預檢與兩題庫首對
status: blocked
depends_on: [TASK-004, TASK-005]
---

# TASK-006 Claude Code 訂閱預檢與兩題庫首對

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E3、E4、E5](README.md#驗收條件)

## 起點與交付

[TASK-004](TASK-004-humaneval.md)、[TASK-005](TASK-005-schedule.md)。交付 doctor.py、backends/claude.py、共用 backend 載入規則及 live 入口。以固定白名單依名稱載入獨立模組，未實作者回報 unsupported。後續兩家只需新增各自模組。串接共用 Harbor Trial、雙槽排程及 Login Container 生命週期。

## 實作範圍

- 交付該家 `init --harness claude` 的一次性 Login Container。只寫專用暫存 profile，驗證新容器可用後再啟用。用量與登入檢查分開。並行 refresh 未通過則限制同來源循序。
- 比對 Harbor 內建 OAuth 與直接 claude -p 的啟動條件，記錄選用理由。Dry 維持外部 OAuth 變數過濾，核對 Linux OS 帳號下專用登入。禁止改產品或將 token 放進 Docker 設定。
- 實作兩模式共用的訂閱檢查、版本綁定、失效處理與禁止付費 fallback。以實際 model、effort、權限及配置摘要比對。
- 實測並固定 Claude Code 在 Native 與 Dry 下必要的 `allowed_hosts`（模型 API、token 更新等），依 CLI 版本保存。驗證 allowlist 下兩模式都能完成登入檢查與單輪呼叫，並確認撤銷這次評測登入的方式。
- doctor --harness claude 與 run 共用 [訂閱放行條件](LLD.md#訂閱放行條件)。按模式記錄初次登入、更新、再次啟動與受阻原因。禁止以測試替身成功推定可登入。

## 驗收

- 驗證 Claude 一般輸入、建立快取、讀取快取各計一次。模擬 Dry 看不到外部 OAuth、只有 API Key 或設定漂移時不得派工。交付後續兩家可用的 backend 契約測試及註冊範例。
- 離線測替身通過與受阻兩條路。無密鑰 Docker 另測同一執行路徑的假值隔離及回收。任何一側未通過則兩側均不發送模型請求，報告列原因。
- 僅在正式驗證獲授權且每級檢查通過後，先跑固定 Terminal-Bench 一對，再以相同批次 resume 選 HumanEval 一對。保留兩模式相同 Task 與 Runtime digest、不同容器、實際模型、時間、用量或缺值原因、原題分數。無實測需標 E5 待驗。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked python -m unittest checks.check_claude
```
