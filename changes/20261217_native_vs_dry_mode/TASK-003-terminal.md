---
id: TASK-003
title: 以 Harbor 驗證單題雙模式與容器回收
status: in_progress
depends_on: [TASK-002]
---

# TASK-003 以 Harbor 驗證單題雙模式與容器回收

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E3、E9](README.md#驗收條件)

## 起點與交付

[TASK-002](TASK-002-plan.md)。使用 TASK-002 的一題 Terminal-Bench 與 TASK-001 的兩種 Agent。交付 images.py、terminal.py、capacity.py 的單筆獨占租約及 smoke --docker 路徑。此階段跨程序獨占執行，保留最多兩個容器的硬限制。

## 實作範圍

- 依 [題單和計畫](LLD.md#題單和計畫) 精簡 v1.json：移除已在 `task.toml` 的資源、映像、網路與時限欄位，改由 `task.toml` 讀取。題目以 `harbor download` 取得，以 `harbor lint` 與 digest 核對。
- 依 [容器契約](LLD.md#容器與執行契約) 準備選中的原題，移除固定首題限制。依 [Runtime 內容](SYSTEM_DESIGN.md#共用-runtime-image-mount) 交付可重建的三家共用 Runtime Image（版本清單、Dockerfile 與 `images.py`）、工具校驗、計時器及唯讀掛載預檢。依 [PoC 紀錄](VALIDATION.md#runtime-掛載驗證) 重播三個環境，分開記錄 CLI 啟動與實際功能。核對差異、實際映像、工作目錄、使用者、服務及限制。只用無憑證建置內容與替身。加入容器內共同計時器。
- 每次嘗試單一 Harbor Trial、獨立容器及暫存區。固定替身提交可辨識產物，跑原 verifier 並讀 reward，允許原題判失敗。另用無模型接線案例證明正向驗收。
- 依 [每輪的安全檢查](SYSTEM_DESIGN.md#每輪的安全檢查) 建立容器邊界：同一個非 root agent 帳號（Harbor `[agent] user`）、`no-new-privileges`、Docker 預設 seccomp 且不加 capability，題目目錄在 Agent 階段前改為該帳號擁有。Agent 結束後結束該帳號所有程序並清空 verifier 目錄，才開始驗收。
- 依 [容器內的 profile](SYSTEM_DESIGN.md#容器內的-profile)，在 install 階段建立 `agent` 帳號，將 `/home/agent` 掛成可執行的 `0700` tmpfs，依模式寫入設定範本與替身登入資料，驗收前刪除整個家目錄。以替身確認 Drydock 能在該帳號下選到 profile，且 tmpfs 未帶 `noexec`。
- `agent.py` 不再寫死 `--worktree`：由各家 backend 定義宣告 Dry 是否帶 `--worktree` 與 Native 輸出格式。Native 與 Dry 傳入同一句路徑說明。
- 建立唯一假憑證的殘留檢查、標籤與清理，涵蓋 Harbor 掛入的 verifier、agent 與 artifacts 三個 Host 目錄。依 [訂閱放行條件](LLD.md#訂閱放行條件) 驗證憑證只在 Agent 階段存在、Agent 階段的 `allowed_hosts` 生效（未列主機連不到）、verifier 讀不到憑證。另以假資料測試 agent 帳號能否替封包設定 gost 的 mark、能否以偽造 SNI 連到白名單外的 IP。任一項不成立時只跑完全無憑證的接線案例，記錄受阻。

## 驗收

- 離線測快取失效、錯誤 digest、原題差異、超過兩容器或未知峰值。另以 Docker 實跑所選題的 sandbox 配對，提供兩個不同容器 ID、相同 Task 與 Runtime digest、image 掛載 RW=false、原題判分與跨輪無殘留證據。
- 正常、錯誤、逾時、取消、重啟後檢查來源未改、映像與一般寫入層、Harbor 輸出及產物無假值。刻意讓隔離檢查失敗時驗證禁止 live。
- 以 Docker 證明 agent 帳號非 root、無法以 sudo 或 setuid 升權、無法設定封包 mark，驗收前 agent 程序已結束、verifier 目錄已清空。
- 交付可重用的 PreparedTask、RuntimeSpec、租約、隔離檢查與 Harbor 執行器介面。驗證不相容平台、路徑衝突及缺少 containerd 時安全停止。離線成功不能替代 Docker 證據。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked python -m unittest checks.check_terminal
```
