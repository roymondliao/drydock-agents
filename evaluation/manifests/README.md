# v1 題單

2026-12-21 在取得任何模型結果前固定。這是目的性抽樣，不能外推至完整題庫。以 manifests/v1.json 的順序為準。

- [Terminal-Bench 2.1](https://hub.harborframework.com/orgs/terminal-bench/datasets/terminal-bench-2-1/5/readme) 從 @5 的 89 題人工挑選單容器、1 CPU、2 GiB、/app 內有明確檔案交付的題目，涵蓋非同步、數值運算、資料整理、跨語言與正規表示式。排除多服務、需要額外付費服務、GPU 或權限調整的案例。選定十題後按題號字典序排列。未選題目不代表不支援。原題可連網，部分 verifier 需要下載套件。十個上游標籤的映像架構經 docker buildx imagetools inspect 查得皆為 linux/amd64。ARM 主機須另驗證執行支援，不自動替換上游環境。
- [HumanEval](https://github.com/openai/human-eval/tree/b9453e8f1865df0a0057a1383767caa400acfbcf) 以題號 0 起算，每隔 33 取一題，共五題。資源和時限是評測端設定。`network_mode = "no-network"` 限制題目與 verifier，模型通道必須另行隔離。平台按本次 Apple Silicon 主機固定。
- 取得來源可用 `uv run --locked harbor download terminal-bench/terminal-bench-2-1@5 -o <暫存目錄>` 和指定 commit 下的 data/HumanEval.jsonl.gz。Harbor revision 為官方 package content hash。另對每個題目及 tests 子樹各自計算 SHA-256，內容為依相對路徑元件排序的 [POSIX 路徑, 檔案 SHA-256] 陣列，以 Python json.dumps 的 ASCII 緊湊格式編碼。HumanEval 固定 gzip 校驗值及 adapter 版本，轉換後依相同規則記錄 Harbor digest、題目目錄及 tests 子樹的雜湊。不得依評測成績修改 v1。
