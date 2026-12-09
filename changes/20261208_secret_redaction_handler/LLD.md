# LLD：輪次診斷的憑證遮蔽

[需求](README.md) · [系統設計與保護邊界](SYSTEM_DESIGN.md)

## 介面與呼叫點

在 `src/drydock_agents/core/redaction.py` 提供以下純函式。沿用既有函式名稱，將 runner 和 Claude adapter 的 import 改指向新模組。

| 介面 | 責任與呼叫時機 |
| --- | --- |
| `redact_native_detail(text: str) -> str` | 完整策略。runner 的收尾區段處理非 None 的 error.detail 與所有 warning.detail；Claude 處理已辨識的原生診斷時也使用它。 |
| `redact_authorization_headers(text: str) -> str` | 僅處理行首的 Authorization 標頭。runner 在有錯誤且工作紀錄含 response 文字時呼叫，涵蓋逾時前擷取的原文。 |
| `native_credential_line(text: str) -> bool` | 判斷 Claude 診斷區塊的下一行是否以憑證欄位或驗證格式開頭；沿用對空白、JSON 大括號、逗號的容忍。只有區塊已開始時才用此判斷延伸它。 |

完整與標頭策略共用同一條標頭規則。None 由呼叫端維持；空字串傳入即回傳空字串。既有的錯誤碼、警告順序與輸出型別沿用目前契約。

## Headroom 實作對照

讀取參考檔時，從 `should_redact_key` 與 `redact_for_wire_debug` 兩個入口對照下表。上游的判定服務於 wire debug；本版的對外行為以本文件的語法表和驗收案例為準。[固定版本的參考檔](https://github.com/headroomlabs-ai/headroom/blob/6f1cd68a7dc24fc66600a1e6057784edd35b1c70/headroom/proxy/wire_debug_redaction_policy.py)

| 上游實作 | Drydock 實作者應如何使用 |
| --- | --- |
| `should_redact_key` 將名稱轉小寫、把連字號換成底線，再比對精確名稱及後綴。 | 在 handler 內共用名稱判斷。解析器先取出原始名稱與語法，例如從旗標取出 `api-key`，從標頭取出 `X-API-Key`。使用正規化名稱做判斷；輸出直接複製原文的名稱與分隔符。環境變數規則須先用原始拼法判斷是否為大寫。 |
| 上游另有可讀名稱、計數後綴、敏感詞及子字串表，例如分詞後命中 `session` 就會遮掉 `session_id`。 | 依下節的語法表實作已定案的名稱與後綴。將 `session_id`、`key_id` 與 token 計數列為保留案例；`session_token` 則依敏感後綴遮值。上游專用的平台標頭、廣泛子字串匹配及以 `session` 為敏感詞的規則均不隨版本帶入。 |
| `redact_for_wire_debug` 可從字典直接取得值，並用 `[REDACTED]` 替換。 | Drydock 以欄位用途選策略，再於文字中辨識值的範圍。診斷沿用本專案的 `[redacted]` 格式與既有 Bearer／Basic 相容標記；`-u` 帳密及 URL userinfo 另由位置規則處理。 |

下例可以直接作為交接測試。同一份文字含有引號中的空白，兩個案例都用完整輸出比對：

| 放置位置 | 輸入 | 預期輸出 |
| --- | --- | --- |
| `warnings[0].detail` | `client --password "EXAMPLE TWO" --max-tokens 100` | `client --password [redacted] --max-tokens 100` |
| 成功的 `response.answer` | `client --password "EXAMPLE TWO" --max-tokens 100` | `client --password "EXAMPLE TWO" --max-tokens 100` |

第一列必須同時辨識旗標名稱及其完整引號值；只把整份結果傳入上游遞迴函式會漏掉它。第二列則要求呼叫端正確選擇處理位置。下節列出各種語法的值邊界，末節列出 CLI 與 MCP 的外部驗收。

## 辨識名稱與值

先依所在語法切出名稱，再做 ASCII 大小寫與分隔符正規化：旗標先去掉前導 `--`，名稱轉小寫並以底線統一連字號。保留原始名稱供輸出。只對敏感名稱、完整別名或指定後綴比對；勿用 `key`、`id` 或 `token` 的任意子字串比對整段文字。

| 語法 | 首版規則 | 合成輸入與應保留部分 |
| --- | --- | --- |
| 標頭與既有診斷欄位 | 保留行首 Authorization、獨立 Bearer／Basic、既有 API key、access token、refresh token、password、authorization 與原生金鑰前綴規則。辨識引號包住的標頭或 JSON 風格欄位；標頭值可含 scheme 與憑證兩部分。 | 行首 `Authorization: Bearer EXAMPLE` 留下 `Authorization: [redacted]`；命令中 `-H "Authorization: Bearer EXAMPLE"` 保留引號與後續選項。 |
| 敏感名稱 | 明列 token、access_token、refresh_token、id_token、api_key／apikey、password、passwd、secret、credential／credentials 等名稱。結構明確的標頭另含 Proxy-Authorization、Cookie、Set-Cookie、X-API-Key。 | `session_token` 的 token 語意成立；`session_id`、`key_id`、`token_count`、`max_tokens`、`input_tokens` 均保留。 |
| 環境變數賦值 | 原始名稱為大寫識別字，且結尾是 TOKEN、SECRET、KEY、PASSWORD、PASSWD、CREDENTIALS 或 _PWD 時遮住賦值。先排除 PWD、OLDPWD。既有大小寫不敏感的診斷欄位規則繼續生效。 | `SERVICE_TOKEN=EXAMPLE`、`CACHE_KEY=EXAMPLE` 遮值；`PWD=/fixture` 保留。 |
| 長旗標 | 以敏感名稱或底線分段後綴辨識，例如 token、password、secret、api_key。支援空白或等號分隔。 | `--password "EXAMPLE TWO" --max-tokens 100` 輸出 `--password [redacted] --max-tokens 100`。 |
| 帳密參數 | `-u`、`--user` 後面是以冒號分隔的帳號與密碼時，將整個參數值替換。涵蓋 `--user=demo:EXAMPLE`。 | `docker run -u 1000:1000` 同樣命中；`python -u`、`git push -u origin main` 保留。 |
| URL userinfo | 在含 `://` 的 URL authority 中定位 `@` 前以冒號分隔的帳密，整段替換，保留 `@`、主機、port、路徑與其餘 URL。 | `https://demo:EXAMPLE@svc.test/a` 留下 `https://[redacted]@svc.test/a`；`ssh://git@svc.test/a` 保留。 |
| URL query | 依 `?`、`&` 與第一個 `=` 找到參數名與值，逐一處理明列的敏感名或其敏感後綴（如 `access_token`、`api_key`、`client_secret`）。值止於下一個 `&`、`#` 或 URL 結尾。 | `?access_token=EXAMPLE&page=2#top` 留下 `?access_token=[redacted]&page=2#top`；重複的敏感參數每個都處理。 |

首版以常見明文語法為準，不解碼及重新編碼整條 URL。未知的簽名鍵、經編碼的參數名、自訂短旗標如 `-pVALUE` 可能漏判。對通用小寫變數名不做後綴推論。標頭或欄位名稱是判斷線索，不從系統環境反查實際值。

## 替換流程

1. 在原文依規則找出要替換的值，以半開區間 `[start, end)` 記錄位置與替換文字。先辨識有明確結構的 URL、標頭、旗標，再處理一般賦值與既有金鑰模式。URL 內依 URL 邊界取值，避免一般參數規則把後面的 `&page=2` 一起吃掉。外層參數本身是機密時則遮掉其整個值。
2. 旗標與賦值支援裸值及成對的單、雙引號；含空白的引號值須整段取出，處理跳脫引號，避免留下值的後半段。缺閉引號的命令參數採保守處理至該行末。完整的引號參數連同值的引號一起替換；保留包住整個標頭或 URL 的外層引號。JSON 風格的診斷片段沿用現有文字輸出（如 `"access_token": [redacted]`），無須重新解析成 JSON。
3. 依起點排序，重疊時取涵蓋完整敏感值的範圍。例如同時命中 Authorization、Bearer 和金鑰前綴，只替換標頭值一次。以原始位置組回結果；既有獨立 Bearer／Basic 的標記 `[redacted authorization]` 可保留，其他新規則使用 `[redacted]`。已完整遮蔽的標記必須視為一個值，重跑完整策略或再跑行首策略均不得產生殘字。
4. 值外的字元照原順序複製，包含 Unicode、行尾空白、LF 與 CRLF。規則僅在記憶體比對，不執行命令、不變更 artifact，也不記錄匹配到的原文。

## 混合內容與輸出順序

Claude 的 `_redact_failed_result` 保留對原生 errors、stderr、API 錯誤行及其接續行的辨識。一般敘述行結束該區塊，其後單獨出現的教學範例不會自動延續上一段。沿用既有「沒有獨立診斷且找不到匹配」時對失敗 result 全文的保守處理，以及 `parse_json_result` 在解析失敗、原生輸出本身可辨識為診斷時的處理。

Runner 收尾時對每一筆 detail 套完整策略。若失敗原文逐字重述已遮蔽的 error.detail，用遮蔽後的 detail 取代該段，再對整份失敗原文套行首規則。這也涵蓋其他 adapter 的原文回音，並保留周圍的部分回答。保留 `TaskResult.result()` 在這之後比對已處理文字的順序；空白或僅重複 detail 的 raw_output 為 null，其他情形保留原有首尾空白。CLI 與 MCP 讀相同結果。CLI 純文字的額外原文接在診斷之後，只在有 raw_output 時輸出。不得對最終 JSON、成功答案或 stderr 的序列化結果整包做字串替換。

## 驗收

| 層次 | 案例與預期 |
| --- | --- |
| 共用規則單元測試 | 每列規則測一個應遮與一個應保留的輸入；加測同一行多個值、引號內空白、跳脫引號、空值、重複 query 鍵、既有替換標記。對每個預期輸出再跑一次，結果逐字相同。既有金鑰前綴與大小寫混用的標頭仍受保護。 |
| Claude adapter | 在同一份失敗原文交錯放入診斷、憑證接續行與字面範例；驗證完整策略只延續到診斷區塊結束。涵蓋原生 JSON、無法解析的輸出、LF／CRLF，以及沒有獨立診斷的既有 fallback。 |
| Runner 與結果 | 成功輪次附警告、失敗輪次附錯誤與多筆警告，各 detail 均遮蔽。對失敗原文另外驗證行首 Authorization、未辨識的部分回答、與 detail 去重、逾時未完整回覆，以及 session_id 可原樣傳入 resume。 |
| CLI／MCP | 用假 harness 產生下列同一組文字。測警告和錯誤兩種路徑，核對 CLI JSON stdout、CLI stderr 及 MCP structuredContent 對應欄位。診斷含預期上下文，沒有任何合成憑證；純文字 CLI 的失敗原文順序正確。再用同一字串當成功答案，驗證逐字保留。 |

複合驗收輸入：

```text
curl -u demo:EXAMPLE_ONE "https://demo:EXAMPLE_TWO@svc.test/a?page=2&access_token=EXAMPLE_THREE" --password "EXAMPLE FOUR" --max-tokens 100
```

診斷欄位的預期全文：

```text
curl -u [redacted] "https://[redacted]@svc.test/a?page=2&access_token=[redacted]" --password [redacted] --max-tokens 100
```

整合測試沿用 `tests/integration/test_worker_io.py` 的 CLI 與 MCP fixture；Claude 解析測試沿用 `tests/unit/test_claude.py`，共用規則另以表格驅動的單元測試覆蓋。實作完成後執行 `uv run pytest -q` 與 `pre-commit run --all-files`。測試資料只使用合成值。
