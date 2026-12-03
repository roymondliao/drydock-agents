# Adapter 重構 LLD

## 契約與相依方向

套件層級仍支援 `from drydock_agents.adapters.codex import CodexAdapter`，其他兩家比照。各套件的 `__init__.py` 從自己的 `adapter.py` 匯出類別；根註冊表沿用原有三個 backend ID。各 adapter 保留現有方法簽名與原生專用選填參數，包含測試直接呼叫的 `command()`。模組由 adapter 向下匯入，plugin 只讀當輪輸入。Core 透過既有契約接收 `(Command, permissions)` 及 `WorkerResult`。[註冊表](../../src/drydock_agents/adapters/__init__.py) · [Command 與 Adapter](../../src/drydock_agents/core/adapter.py)

## 每家命令組合

| Backend | 搬移與資料流 | 驗收重點 |
| --- | --- | --- |
| Codex | 將 dry 設定、MCP 枚舉、登入檢查與類別移至 adapter.py。web.py 依布林值回傳 live 或 disabled，供 adapter 同時組成 web_search 設定與回報。workspace_access.py 處理版本檢查、基準查詢、當輪 roots 及續接還原。parse 委派既有 output.py。 | 保留 exec／resume 順序、stdin 標記、MCP override 與 output-schema 暫存參數插入位置。 |
| Claude Code | workspace_access.py 接收 task 和選填 access，產生額外目錄 argv 與核准規則兩個 tuple，沿用字元驗證、shell quoting 與欄位診斷。adapter.py 組合基本工具與 Edit 規則。web.py 提供開啟時額外的 WebFetch、WebSearch、curl／wget 核准及停用時的空集合。 | 一次輸出完整 tools 與 allowedTools，維持既有順序。普通 test_argv 的 cwd 與精確 Bash 核准、auth status 診斷、dry-settings.json 資源及 output.py 解析均納入驗收。 |
| Agy | workspace_access.py 承接版本與目錄規則、原生 /permissions 查詢及 global allow／deny 解析。web.py 產生 Drydock 的 URL deny 增量與 web 權限摘要，並提供既有搜尋警告。adapter.py 合併原生 deny、基本 mcp deny 與 URL deny，依原順序去重。存在 scope 時加入 sandbox，把原生 allow 與 scope rules 合併。 | 開啟 web 只移除 Drydock 自行附加的 URL deny，保留原生 deny。每輪只產生一份 permissions settings。輸出警告沿用既有觸發條件。 |

### Agy 串流與錯誤處理

`protocol.py` 提供事件解碼、conversation UUID 驗證、stdin 編碼和 accept_input callback。續接收到符合預期 ID 的 init 後才送任務。`output.py` 共用事件與 ID 解析，檢查 result 數量、最終 session 衝突、partial response、工具與 web 警告。權限查詢與輸出解析都從 `diagnostics.py` 匯入 `native_error` 和 `failure_detail`。[Agy 協定](../../src/drydock_agents/adapters/agy/protocol.py) · [Agy 輸出](../../src/drydock_agents/adapters/agy/output.py) · [Agy 診斷](../../src/drydock_agents/adapters/agy/diagnostics.py)

## 遷移與驗證

每家一次搬移類別、匯出與使用到的測試替身。測試若引用私有 helper，改到新定義位置；monkeypatch 指向執行時查找該函式的模組。例如 Agy 查詢與啟動程序都用到 profile_command，原生測試的 loopback 設定要涵蓋兩條路徑。[Agy 單元測試](../../tests/unit/test_agy.py) · [Agy 原生權限測試](../../tests/integration/test_agy_workspace_access_native.py)

先留下三家 web 開／關與 start／resume 的基準，逐 backend 比對 Command 的 argv、cwd、環境、暫存設定檔內容及位置、權限摘要、結果與錯誤。比較暫存檔時以內容和參數位置為準。再以 fixture 驗證 CLI／MCP 的公開結果，並在 wheel 安裝環境確認資源可讀。原生測試另記 harness 版本、執行結果及跳過原因。各 backend 的修改可單獨回退。
