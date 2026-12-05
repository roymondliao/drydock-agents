# BUG-004：worker 答覆中的 `&` 被轉成 HTML entity

## 摘要

agy worker 以 `finish` 工具送出的答覆含有 shell 指令 `cd ... && source .venv/bin/activate && ...`。Drydock 回傳給 host 的 `response` 與 `structured_response.answer` 中，`&&` 變成 `&amp;&amp;`。答覆是 Markdown 純文字，不應做 HTML escape；指令被改寫後，host 若照抄就會執行錯誤的指令。

## 證據

Session `2aa9f9ff-663d-47f1-9f44-01d6f18eb645` 的第 3 輪（`resume`，2026-12-04 15:37 UTC）：

- agy transcript（`~/.drydock-agents/agy/.gemini/antigravity-cli/brain/2aa9f9ff-663d-47f1-9f44-01d6f18eb645/.system_generated/logs/transcript.jsonl`）step 87 的 `finish` 工具參數 `answer` 含原始的 `&&`；整個 transcript 與 `transcript_full.jsonl` 都沒有 `&amp;`。
- Drydock 的結果：

  ```text
  - 指令：`cd /Users/yuyuliao/trust_the_process/trading &amp;&amp; source .venv/bin/activate &amp;&amp; TMPDIR=... pytest tests/unit/frontend/test_simulation.py`
  ```

  `response` 與 `structured_response.answer` 兩個欄位都一樣被轉換。

因此轉換發生在 agy 的 `finish` 之後：可能是 agy 輸出最終答覆的路徑，或 Drydock 解析 agy 輸出的路徑。從 host 端無法再細分，需在 drydock-agents repo 以 agy 的原始 stdout 確認。

### 第二次發生（不同 session，`start`）

Session `fb22a873-599a-48c1-ab62-50f1aa621be6`（TASK-002，2026-12-04，agy `start` 第 1 輪）的答覆也有同樣情況：驗收指令 `cd ... && source .venv/bin/activate && awk ...` 在 `response` 與 `structured_response.answer` 中都變成 `&amp;&amp;`。所以問題不限於 `resume`，`start` 也會發生，而且可以穩定重現。

## 其他觀察

同一 session 第 2 輪的答覆含 `\"`、`|` 等字元，沒有被轉換；該輪答覆沒有 `&`、`<`、`>`。所以目前只確認 `&` 會被轉換，`<`、`>` 尚未驗證。

## 重現條件

1. Backend：agy 1.5.24。
2. Task 要求 worker 在答覆中原樣寫出含 `&&`、`<`、`>` 的指令，例如 `echo a && echo b > /dev/null`。
3. 比對 agy transcript 中 `finish` 的 `answer` 與 Drydock 結果的 `structured_response.answer`。

## 預期行為

`structured_response.answer` 與 worker `finish` 的 `answer` 逐字相同，不做 HTML escape。

## 調查結果（2026-12-05）

### 結論：不是 Drydock 的問題

`&amp;` 是 host（Claude Code）在把 MCP 背景 Task 的結果放進 `<task-notification>` 通知時加上的。Drydock 輸出的答覆、MCP server 送出的資料都沒有被轉換。依 Drydock 的範圍（只處理流程與 native harness 的設定），本問題不在 Drydock 修正。

### 驗證

同一個 task（不使用工具，答覆原樣寫出 `` `cd /a && echo "x" > /dev/null; test 1 -lt 2 && echo <ok> | cat & echo 'q'` ``），逐層比對：

| 層 | 結果 |
| --- | --- |
| Drydock 原始碼 | 沒有任何 HTML escape |
| agy stdout（1.5.24、1.5.25） | `&`、`<`、`>` 以 JSON 的 `&`、`<`、`>` 輸出，解碼後是原字元 |
| Drydock CLI（`dry-worker start --json`，worker 有使用工具） | `response`、`structured_response.answer` 原樣保留 |
| Drydock MCP server 送出的資料（stdio 直接收 `tasks/get` 的回覆） | 原樣保留 |
| Claude Code 收到的 Task 通知 | `&` → `&amp;`、`<` → `&lt;`、`>` → `&gt;`；`"`、`'` 不變 |

只有最後一層被轉換，轉換的字元正好是 XML 文字跳脫的三個字元。這也符合原報告的觀察：`"`、`|` 沒有被轉換。

原報告的其他推測：

- 「`finish` 參數 `answer` 是包了兩層的字串」：這是 transcript 的儲存格式，正常的 round 也一樣，與本問題無關。
- 「agy 版本」：agy 已在 2026-12-05 自動更新為 1.5.25；兩個版本的 stdout 都沒有轉換。

### 對 main agent 的影響

main agent 照抄通知裡的指令時，可能會執行到 `&amp;&amp;`。這是 host 的行為，Drydock 不處理。
