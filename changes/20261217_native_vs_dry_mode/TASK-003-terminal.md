---
id: TASK-003
title: 以 Harbor 驗證單題雙模式與容器回收
status: in_progress
depends_on: [TASK-002]
---

# TASK-003 以 Harbor 驗證單題雙模式與容器回收

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E3、E9](README.md#驗收條件)

## 起點與交付

[TASK-002](TASK-002-plan.md)。使用 TASK-002 的一題 Terminal-Bench 與 TASK-001 的兩種 Agent。交付 images.py、terminal.py、capacity.py 的單筆獨占租約及 run --sandbox。此階段跨程序獨占執行，保留最多兩個容器的硬限制。

## 實作範圍

- 依 [容器契約](LLD.md#容器與執行契約) 產生本地單題副本。核對差異、實際映像、工作目錄、使用者、服務及限制。只用無憑證建置內容與替身。加入容器內共同計時器。
- 每模式單一 Harbor job、獨立容器及暫存區。固定替身提交可辨識產物，跑原 verifier 並讀 reward，允許原題判失敗。另用無模型接線案例證明正向驗收。
- 建立唯一假憑證的隔離檢查、標籤、清理與殘留檢查。驗證受控工具身分與 verifier 無法讀取。隔離不成立時只跑完全無憑證的接線案例，記錄受阻。

## 驗收

- 離線測快取失效、錯誤 digest、原題差異、超過兩容器或未知峰值。另以 Docker 實跑所選題的 sandbox 配對，提供兩個不同容器 ID、同一 digest、原題判分與跨輪無殘留證據。
- 正常、錯誤、逾時、取消、重啟後檢查來源未改、映像與一般寫入層、Harbor 輸出及產物無假值。刻意讓隔離檢查失敗時驗證禁止 live。
- 交付可重用的 PreparedTask、租約、隔離檢查與執行器介面。離線成功不能替代 Docker 證據。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked python -m unittest checks.check_terminal
```
