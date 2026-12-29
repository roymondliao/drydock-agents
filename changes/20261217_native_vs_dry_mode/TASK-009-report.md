---
id: TASK-009
title: 完整批次與最終報告（S6）
status: done
depends_on: [TASK-007, TASK-008]
---

# TASK-009 完整批次與最終報告（S6）

[派工與交接](LLD.md#派工與交接) · [操作入口](LLD.md#操作入口) · [驗收 E5、E6、E7、E8、E10](README.md#驗收條件)

## 起點與交付

[TASK-007](TASK-007-schedule.md)、[TASK-008](TASK-008-humaneval.md)。整合三家與兩種題庫，跑完整 45 對並產生最終報告。擴充 report.py、操作說明及 VALIDATION.md。沿用 TASK-001 的量測案例及 TASK-007 的 JSON 紀錄和恢復規則。不得在 report 時自動補跑缺項。

## 實作範圍

- 依 [報告規則](LLD.md#量測與離線報告) 從各批次的結果紀錄按題庫與 harness 動態分組，產生逐題明細與摘要，支援 Markdown、JSON、CSV 匯出。列首次嘗試、額外重跑、未執行、延後、受阻與覆蓋限制。各模式分列分母及通過率百分點差。
- 完整離線替身與部分批次都需可重算。禁止把缺值補零、跨設定湊對或將任務次數當請求數。
- 更新安裝、預覽、doctor、單對試跑、恢復與報告步驟。整理 E1–E10 各項證據及未放行原因，不發布或上傳。

- 跨批次合併、`--format` 與 `--output` 依[合併報告與匯出](LLD.md#合併報告與匯出)。文件與 E1–E10 證據由主 agent 整理，worker 只實作程式與測試。

## 驗收

在 `evaluation/` 預覽選題可用 `uv run --locked python -m drydock_eval plan --campaign preview --suite terminal-bench-2.1`。

- 以 90 筆替身及部分紀錄各產生六組，含整家受阻。驗證 LLD 三題時間案例的總和為 30 秒與 39 秒，並檢查快取、單側缺值、逾時、限流及分母為零。
- 改變資料列插入順序重算仍逐位元相同。注入重跑、跨批次、設定變更、未知 schema、假密鑰與聊天內容，確認拒絕衝突且不洩漏。報告期間沒有模型、Docker 或網路操作。
- E5 至少一家有兩題庫真實配對才可通過。完整 90 筆正式執行經使用者授權後進行，不屬於自動驗收。

從 repo 根目錄執行本任務交付的離線測試。另依派工規則跑 pre-commit，分列實測與待驗項目。

```sh
cd evaluation
LITELLM_LOCAL_MODEL_COST_MAP=True uv run --locked pytest -q tests/unit/test_report.py
```

## Review 後驗證紀錄

2026-12-29：

- `export.py` 提供合併與匯出，離線測試 `155 passed`，pre-commit 通過。
- 以 `claude-sonnet-5-6-medium` 與 `codex-gpt-6-1-terra-max` 兩個真實批次合併：通過率、時間與 tokens 總和和另一支獨立計算的腳本一致，agy 列為 30 次未執行。交換批次順序結果相同，兩個批次原有的 `report.md` 逐位元不變，批次紀錄沒有變動。
- agy 1.6.3 的 `--print-timeout` 在 Runtime 內實測預設為 `0s`（等到執行完成），Native 不會比題目時限提早中止，不需調整。
- 各項驗收證據見 [E1–E10 證據](VALIDATION.md#e1e10-證據)。
- 依使用者決定調整報告：移除中位數與「幾題較省」，以通過率、未快取輸入、輸出與時間為主，快取、輸入與總量列為參考，差異一律為 Dry 減 Native。只改報告呈現，沒有更動任何執行紀錄。離線測試 `156 passed`，pre-commit 通過。
- agy 正式批次 `agy-gemini-helium-medium`（09:44–10:33，單獨執行）：三十次都有結果且已清理，每對使用不同容器、相同的 Task 與 Runtime digest，權限拒絕皆為 0，總和與獨立計算一致。agy 沒有回報實際模型，報告只列要求的模型。

正式結果，共 45 對、90 次，全部通過。完整報告見 [REPORT.md](REPORT.md)，由 `report` 命令產生，請勿手動修改。差異為 Dry 減 Native，負值代表 Dry 用得較少：

| Harness | 通過率（Native／Dry） | 未快取輸入 | 輸出 | 時間 | 快取讀取（參考） |
| --- | --- | ---: | ---: | ---: | ---: |
| Claude Code（`claude-sonnet-5-6`、medium） | 15/15、15/15 | −41.38% | −2.26% | −24.60% | −52.41% |
| Codex（`gpt-6.1-terra`、max） | 15/15、15/15 | +15.27% | +5.91% | +1.88% | +10.87% |
| agy（`gemini-helium-medium`、CLI 預設） | 15/15、15/15 | +11.74% | +2.68% | +36.67% | +53.41% |

每題每模式只執行一次，只代表選定的十五題與乾淨 profile，不能跨家比較。這批題目全部通過，只能說沒有看到能力變差，不能分辨更難的題目上是否有差距。
