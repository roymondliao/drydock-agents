# 本機 MCP 派工 skill 的低階設計

此設計實現[系統設計中的載入流程](../../docs/System-Design.md#claude-code-如何經-mcp-載入派工-skill)。工作清單見 [TASK-001](./TASK-001-publish-dispatch-skill.md)，實證與原生限制見 [驗收紀錄](./ACCEPTANCE.md)。

## 發布內容與檔案生命週期

建置輸入固定為 plugins/drydock-agents/skills/dry-worker/。以該目錄為根保留以下相對路徑。SKILL.md 的 frontmatter 提供名稱與描述，其內部連結在 plugin 與 MCP 兩條路徑都能解析。

| 相對路徑 | 公布的資源 URI |
| --- | --- |
| SKILL.md | `skill://dry-worker/SKILL.md` |
| reference/mcp.md | `skill://dry-worker/reference/mcp.md` |
| reference/cli.md | `skill://dry-worker/reference/cli.md` |

建置時把上述來源映射成安裝資源；sdist 必須包含重建 wheel 所需的輸入。安裝後依套件位置定位資源，例如以 `importlib.resources.files("drydock_agents")` 取得套件內資料。實作應先用專案的 uv_build 驗證資源映射，若採用 distribution data，則從該 distribution 的安裝檔清單定位。一般建置與 editable 開發環境均要能啟動 server，不能依賴 cwd、使用者的 plugin 安裝位置或手動同步副本。缺檔或 frontmatter 無效時，server 啟動應指出有問題的套件資源並提示重新安裝；不得改從使用者目錄搜尋。

## Server 接線

在既有 `make_server(runner)` 建立 server 時，使用 `Skill.from_directory` 讀取已安裝的目錄，以 `SkillCatalogProvider([skill])` 傳入 `FastMCP("dry-worker", providers=[...])`。此固定 catalog 只含 dry-worker。鎖定版本的 provider 已附帶 `SkillsExtension`，由 FastMCP 產生 manifest、digest、標準方法與資源。既有 `_WorkerTasks(runner)` 繼續註冊於同一 server。Skill 的讀取路徑無須呼叫 Runner、backend discovery 或設定工具。[FastMCP Skills provider](https://gofastmcp.com/docs/servers/skills)

## Host 與協定契約

| 操作 | 輸入與可觀察結果 |
| --- | --- |
| 發現 | 支援 Skills 擴充的 host 呼叫 `skills/list`，取得名稱、描述與 manifest。已知入口 URI 時可用 `skills/get` 讀取該項 metadata。 |
| 載入 | 使用者呼叫 `/<server>:dry-worker` 或 main agent 依描述選用。Claude Code 依原生政策決定是否載入，依 manifest 用 `resources/read` 取得入口與所需 reference。指引供 main agent 使用。 |
| 派工 | Main agent 依已載入的 MCP 指引處理 worker 選擇，另外呼叫 `start` 或 `resume`。Tasks 能力未知時先試原操作一次；取得 handle 後只跟進該 handle。僅派工前 `-32021` 且允許替代時才轉背景 CLI。 |
| 相容 | 不使用 Skills 擴充的 host 仍可直接列舉和使用工具。Codex 與 agy 保留原生 plugin 指引。worker 端沿用原生 profile、權限與 dry 政策。 |

互動驗收應選用符合官方條件的 Claude Code、模型與帳號，並遵守組織對 MCP skills 的設定。`claude -p` 或自訂模型服務無法驗收這項互動功能。[Claude Code 的適用條件與授權](https://code.claude.com/docs/en/mcp#use-skills-from-mcp-servers)

## 驗收矩陣

| 層次 | 重跑方式與判準 |
| --- | --- |
| 發行產物 | 在暫存目錄執行 `uv build --out-dir <dist>`（從 repo 指定專案來源），將從 sdist 建出的 wheel 安裝至新的 venv；切至 repo 外，以該 venv 的 dry-worker 啟動 STDIO。排除 editable 安裝與 repo 的 PYTHONPATH。 |
| 標準協定 | 經 STDIO 確認 `io.modelcontextprotocol/skills`、列舉與單項查詢，逐一讀取表列 URI，比對實際 bytes 與來源。請求不存在的檔案應取得協定錯誤。以隔離 fixture 確認上述操作零次啟動 worker、未寫啟用清單。 |
| 相容性 | 用既有不使用 Skills 的 client 驗證工具列舉、required Tasks 成功派工與續接，以及缺少 Tasks 時既有的拒絕診斷。 |
| 原生 Claude Code | 從無本機派工 skill 的新互動 session，只連到已安裝的 server。記錄版本、註冊名稱、可見的 namespaced skill 和實際載入；給本輪唯一代號，經 MCP 派工並比對終態工具結果、session ID 與主對話取得的回覆。僅看到 slash command、讀到資源或收到 handle 各只能證明對應步驟。 |

驗收紀錄應明列已通過及受阻步驟。Claude Code 的原生載入與交付需有該 host 的實測證據，STDIO fixture 可獨立完成 server 契約驗證。
