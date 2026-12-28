---
id: TASK-012
title: 不同 harness 的批次同時執行
status: in_progress
depends_on: [TASK-007]
---

# TASK-012 不同 harness 的批次同時執行

[排程設計](SYSTEM_DESIGN.md#以題目與模式排程) · [驗收 E10](README.md#驗收條件)

## 起點與交付

原設計允許全機最多兩個容器、不同 harness 並行。TASK-007 為了不影響耗時比較，先做成全機一次一個 trial。2026-12-28 使用者確認恢復原設計：不需要的只有「相同 harness 同時執行」。

## 實作範圍

- `capacity.py`：
  - `shared(peak, harness)` 供 live 批次使用，占一個名額，同一家互斥，總數不超過二。
  - `exclusive(peak)` 供替身與邊界檢查使用，占滿兩個名額。
  - 預約前檢查的殘留容器，排除屬於本 checkout 使用中租約的容器（以 `trials/<label>/` 是否存在判斷）。
  - `recover_smoke` 先確認所有租約的程序都已結束，才清理容器與暫存區。
- `live.py`：批次改用 `shared`。每個 trial 開始與結束時取樣其他租約，寫入結果的 `overlaps`。
- `report.py`：有重疊時在該欄標示 `overlap=<harness>`。

不做：單一命令同時跑多家的排程器。各開一個 `run --live` 即可。

## 驗收

- 離線：兩家可同時持有租約；同一家、第三家、需要兩個名額的 trial、獨占檢查都被拒絕；不屬於使用中租約的容器會擋下派工；仍有批次執行時 `--recover` 拒絕；重疊寫入結果與報告。
- Docker（不呼叫模型）：兩個程序以不同 harness 同時跑接線配對，並確認其他請求被拒絕。
- 兩個平台重跑邊界檢查。
- 經使用者授權後，兩家的真實批次同時執行。

## 驗證紀錄

2026-12-29：

- 離線測試 `142 passed`，pre-commit 通過。
- Docker 接線：`codex`（`polyglot-c-py`，amd64）與 `claude`（`HumanEval/0`，arm64）同時執行，各兩模式 reward 1，四個 trial 都取樣到對方。期間第三家 `agy`、同一家 `codex` 與獨占的 `smoke` 都回報 `Capacity unavailable or cleanup pending`。結束後無容器、租約或暫存殘留。
- 兩個平台的邊界檢查各六項通過，Codex 十五題預檢全部通過，無殘留容器。
- 待驗：兩家的真實批次同時執行。
