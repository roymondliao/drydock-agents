---
id: TASK-002
title: 在 CLI stderr 顯示 backend 進度
status: completed
depends_on: [TASK-001]
---

## 目標

直接呼叫 CLI 或在背景擷取 `stderr` 時，可以在派工完成前辨識 backend。[LLD](LLD.md#3-cli-接線)

## 實作

- 在 `start` 與 `resume` 加入 `--progress`。兩個命令都經 `_run_round` 接上共用 Runner 進度。
- 文字模式預設顯示 backend，JSON 模式只在明確指定 `--progress` 時顯示。選定 worker 後將 `Backend: <名稱>` 寫一行到 `stderr` 並立即 flush。
- 沿用 `_result` 的輸出和既有退出碼。`--input-format` 繼續獨立控制 stdin 格式。

## 驗收條件

- [x] Fixture 還在執行時，從 `stderr` 可讀到 `start` 和 `resume` 各自的 backend，且每輪只印一次。文字模式的 `stdout` 仍可取得完整回覆。
- [x] `--json --progress` 的 `stdout` 是單筆最終 JSON。單獨使用 `--json` 時，既有成功 `stderr` 與錯誤診斷測試通過。
- [x] 以兩個 CLI 程序同時派給不同 backend，各程序只收到自己的進度。
