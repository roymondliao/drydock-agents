# 開發者手動驗收

用這份手冊從使用者的入口檢查 Drydock。第一次可先做 CLI 首輪；改動續接、MCP 或 plugin 時再選相應案例。每次記下 Git revision、host 與 worker 版本、呼叫方式和實際結果。過去各版的測試數字與原生觀察保存在[歷史驗收筆記](Historical-Verification-Notes.md)。

## 準備環境

從 repo 根目錄在同一個終端執行。下列步驟使用本機已設定、允許用於測試的 worker；真實模型呼叫會使用該帳號額度。範例選 Claude，亦可換成已啟用的 Codex 或 agy。

```sh
uv sync --locked
export PATH="$PWD/.venv/bin:$PATH"
review_dir=$(mktemp -d)
export DRY_WORKER_WORKSPACE_ROOT="$review_dir/workspaces"
backend=claude
dry-worker backends --json
```

確認目標 backend 的 `installed`、`enabled`、`available`。若尚未設定，由使用者在終端執行 `dry-worker init`。清單及登入屬於該 OS 帳號；暫存 workspace 只隔離工作檔。要測 MCP，讓 host 的 Drydock server 使用同一 OS 帳號與同一個 `DRY_WORKER_WORKSPACE_ROOT` 絕對路徑，再重新載入 server。[Worker profiles](Worker-Profiles.md) · [MCP 註冊方式](../README.md#手動設定-mcp)

## 1. 首輪能否交付可用的全文？

```sh
printf '%s' '四位同事午休有 20 分鐘，預算為零且下雨。請提兩種室內活動，各說明第一步。' |
  dry-worker start --backend "$backend" --json > "$review_dir/first.json"
echo "$?"
cat "$review_dir/first.json"
```

**通過條件**是退出碼 0、`status` 為 `completed`、有原生 `session_id` 和私有 `workspace`，且 `config_dir` 對應所選 backend。確認 `response` 等於 `structured_response.answer`，並且 `structured_response.artifacts` 是字串陣列。讀完全文，確認兩個活動都符合限制。若失敗，記下 `error.category`、`error.code`、`error.field`、`error.detail`、`error.remedy` 與已有的部分結果。

結構化輸入可用下列方式驗收。用 MCP 重跑時，將物件的相同欄位和 `backend` 放入 `start` 參數。由主代理檢查回答是否符合要求。需補答時，用原 binding 明確發送新一輪。

```sh
printf '%s' '{"task":"提兩個午休活動","context":"四位同事，外面下雨","requirements":["預算為零","各列出第一步"]}' |
  dry-worker start --backend "$backend" --input-format json --json
```

## 2. CLI → MCP → CLI 能否接回同一段對話？

1. 另開 CLI 首輪。用上一例的指令，將問題換成「活動代號是〈自行挑選的隨機代號〉，預算 3179 元。請提一個戶外方案，只用對話記住代號和預算」。保存 JSON。
2. 在已註冊 Drydock 的 host 要求用 MCP `resume`，帶入首輪的 `backend`、`session_id`、`workspace`。追問「下雨了，請報出上一輪的活動代號和預算，改提一個室內方案」。追問只給這句話。記錄 task handle 並等到終態。
3. 把第二輪結果的原生 ID 和 workspace 填入下列指令，追問時只提供新支出。

```sh
printf '%s' '已付訂金 249 元，請報出活動代號和剩餘預算。' |
  dry-worker resume --backend "$backend" --session-id '<原生 session_id>' \
    --workspace '<第二輪 workspace 的絕對路徑>' --json
```

**通過條件**是三輪的 backend、原生 ID、workspace 和 profile 相同；第二輪記得原代號與 3179，第三輪記得代號且餘額為 2930。若 host 回 `-32021`，記錄該入口缺少 Tasks 能力；這次 MCP 續接驗收受阻。取得 handle 後只跟進原任務。

## 3. Worker 能否產生檔案？

從新的 `start` 要求「在本輪 workspace 建立 welcome-draft.md，內含兩個適合雨天的迎新活動」。核對 `structured_response.artifacts` 中聲明的路徑，再從回傳的 workspace 打開實際檔案，核對位置、檔名與內容。若回答只有「需要授權」或「已建立」而目錄內沒有該檔，記錄實際結果。需要驗數值正確性的程式交付案例時，可參考[一維 k 近鄰迴歸案例與測資](Historical-Verification-Notes.md#knn-example)。

## 4. Agent host 能否發現並使用 Drydock？

依[plugin 指南](../plugins/README.md)在要測的 host 安裝 skill，開新 session。請它透過指定 backend 記住一個新代號，再要求同一個 worker 回覆上輪代號。查看原始工具事件，記下 skill 載入、實際使用 CLI 或 MCP、兩輪結果及 binding。若目標是測 MCP，明確要求只走 MCP。安裝成功、列出工具與取得 worker 回覆應分項記錄。

驗首次 MCP 選擇時，使用獨立測試帳號，讓帳號清單與程序覆寫均未設定。先列舉工具，接著要求新派工，觀察是否出現 worker 多選；首次取消應保留原狀。另一次選取並確認後，從 CLI 查看生效清單，重啟 server 再派工，確認不重問。記錄 host 的呼叫模式；若只取得 CLI 指引，記錄表單驗收受阻及具體原因。[首次設定與已知 host 限制](../changes/20261130_mcp_worker_onboarding/ACCEPTANCE.md)

## 如何回報

每個案例記「通過／失敗／受阻／未測」、預期、觀察與工具證據位置。分別標示真實已登入模型、原生 CLI 搭配 loopback 模型，或 harness 替身。並行、中斷、EOF、無效 ID 與原生權限邊界可用既有測試重跑，命令見 [AI agent 測試手冊](Agent-Testing-Guide.md)。
