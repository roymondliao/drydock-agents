# Adapter 重構系統設計

## 執行流程

CLI 和 MCP 將 start／resume 解析為共用請求。Runner 選擇 backend、profile 和 workspace，把本輪選項交給已註冊的 adapter。Adapter 準備一份原生 Command 和權限摘要。Execution 建立需要的暫存設定檔、啟動子程序並收集輸出；adapter 將輸出解析為 WorkerResult，Runner 完成該輪狀態更新。[Runner](../../src/drydock_agents/core/runner.py) · [Execution](../../src/drydock_agents/core/execution.py)

```text
adapters/
  __init__.py                 BACKENDS 註冊表
  models.toml                 init 使用的模型與 effort 資源
  <codex|claude|agy>/
    __init__.py               匯出原有 adapter 類別
    adapter.py                基本 dry 設定、setup、命令組合與契約入口
    workspace_access.py       原生工作目錄與逐輪授權
    output.py                 結果、使用量、session 與原生診斷
    plugins/
      __init__.py
      web.py                  本輪 web 設定與相應回報
    diagnostics.py            Agy 權限查詢與輸出共用的原生錯誤解析
    protocol.py               Agy 的串流編碼與 resume 交握
    dry-settings.json         Claude Code 的套件資源
```

## 設計決策

- **基本派工沿用 adapter 與 Core。** Adapter 持有原生 CLI 旗標的排列順序，Execution 持有執行中子程序。Runner 擁有逾時、取消、工作目錄和結果生命週期。
- **Plugin 由各家 adapter 明確匯入。** Plugin 使用該 harness 的原生設定格式，以本輪參數計算回傳值。Adapter 每輪把基本政策、workspace 規則與功能設定合成一次；共享的 adapter 實例只保存可跨輪共用的靜態資訊。並行派工的不同權限因此能分別組裝。
- **停用選項也是原生政策的一部分。** Codex 要顯式停用搜尋，Agy 要增加 URL deny 並回報原生搜尋能力。基本派工仍會取得 web 模組的停用設定。
- **後續 browser 功能沿用相同位置。** 各家的 `plugins/browser.py` 在功能實作時加入，負責固定入口的原生授權。共用 runner 擁有測試 argv、程序及產物。Web 與 browser 並用的驗收隨 browser 功能交付。[Browser E2E 的功能需求](../20261203_worker_browser_e2e/README.md#功能需求)
