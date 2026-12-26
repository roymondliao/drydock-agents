---
id: TASK-004
title: Claude Code 端到端首對（S1）
status: todo
depends_on: [TASK-003, TASK-010]
---

# TASK-004 Claude Code 端到端首對（S1）

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E3、E4、E5](README.md#驗收條件)

## 起點與交付

[TASK-003](TASK-003-terminal.md)。第一個 vertical slice：一家 harness、一道題，從登入走到報告。題目固定為 Terminal-Bench `polyglot-c-py`，只跑 Claude Code 的 Native 與 Dry 各一次，依序執行，不接排程器。交付 `init --harness claude`、`backends/claude.py` 的真實用量解析、`doctor --harness claude`、live 入口，以及沿用 TASK-001 store 與 report 產生的單列報告。後續兩家只需新增各自的 backend 模組與登入步驟。

## 實作範圍

- 先跑最簡路徑再補檢查：使用者手動完成登入後，在無題目的容器以該登入跑一次 `claude -p`，觀察登入資料在 Linux 的實際位置、會連線的主機與輸出格式，再依觀察寫程式。不憑文件假設。
- 交付 `init --harness claude`，由使用者觸發：建立 `~/.drydock-eval/claude/`（`0700`），以 Runtime 唯讀掛入、非 root、`no-new-privileges`、`--cap-drop ALL` 的一次性互動容器執行 `claude auth login --claudeai`，`CLAUDE_CONFIG_DIR` 指向可寫掛入的該目錄，登入後顯示 `claude auth status`（不輸出 email），容器即刪。不自動驗證或切換登入資料。另交付 `init --harness claude --check`：以新容器唯讀掛入該目錄、複製到 tmpfs 後執行 `claude auth status`，顯示是否登入、登入方式與訂閱類型（不含 email），由使用者判斷，不寫回。兩個指令都寫進 `evaluation/README.md`。trial 只唯讀讀取該目錄，不存在時提示先執行 `init`。Dry 維持 Drydock 的外部 OAuth 變數過濾，不改產品，不把 token 放進 argv、Docker 設定或映像。
- trial install 時把登入資料從唯讀來源複製到 `/home/agent` tmpfs 內該模式的 profile 目錄，設定由同一份範本產生，依 [容器內的 profile](SYSTEM_DESIGN.md#容器內的-profile)。
- 實測並固定 Claude Code 在 Native 與 Dry 下必要的 `allowed_hosts`，依 CLI 版本保存。確認題目映像缺 CA 憑證時 CLI 能否連線，不能時記錄處理方式。驗證 allowlist 下兩模式都能完成單輪呼叫。
- live 入口放行前依序檢查：TASK-003 的邊界紀錄相符、登入目錄存在、容器環境不含 API Key、兩模式的模型、effort、權限與配置摘要一致。任一項不符時兩模式都不送模型請求，記錄原因。
- 跑完把時間、用量（一般輸入、建立快取、讀取快取、輸出）或缺值原因、原題分數寫入 store，以 report 產生該對的一列。確認撤銷這次評測登入的方式。

## 驗收

- 離線測用量解析：一般輸入、建立快取、讀取快取各計一次。測登入目錄不存在（提示先執行 `init`）、容器環境含 API Key、設定漂移、缺邊界紀錄時不派工，Dry 看不到登入時記為失敗並保留原因。
- Docker 假憑證路徑沿用 TASK-003，結果不變。
- 經使用者授權後跑 `polyglot-c-py` 真實一對：兩個不同容器、相同 Task 與 Runtime digest、實際模型、時間、用量或缺值原因、原題分數，trial 目錄與 store 掃描無 token，報告出現該列。只要有真實結果即記 E5 部分通過，失敗或受阻也要有具體原因。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked pytest -q tests/unit/test_claude.py
```
