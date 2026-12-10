# 瀏覽器結果與遺留通道的清理設計

狀態：系統設計已確認。實作契約與分工見 [LLD](LLD.md)。需求與驗收案例見 [README](README.md)。

## 觸發點與執行層級

CLI 和 MCP 共用 `Runner`。當 `start` 或 `resume` 啟用 browser 且成功進入 `BrowserRound`，runner 即可排程清理並繼續準備 worker。驗證失敗、通道準備失敗、一般 worker 呼叫及單純啟動 MCP server 都會略過此步驟。[派工入口](../../src/drydock_agents/core/runner.py)

掃描由 **runner process 內的一個 asyncio task** 協調。runner 保存 task 的參照並接收其例外。它獨立於單輪 worker task，不占用 worker 名額。阻塞式檔案操作分批交由同一 process 內的執行緒執行，每次最多一批在途。清理只在 browser 呼叫時觸發，無須排程服務或額外的清理 process。

```mermaid
sequenceDiagram
    participant M as Main agent（CLI 或 MCP）
    participant R as Runner
    participant S as 同一 process 內的掃描 task
    participant W as Worker
    M->>R: 啟用 browser 的 start 或 resume
    R->>R: 建立本輪結果與通道，持有輪次鎖
    R--)S: 排程一次掃描檢查
    par 派工與回傳
        R->>W: 執行本輪工作
        W-->>R: 本輪結果
        alt MCP
            R-->>M: 回傳 worker 結果，掃描可繼續
        else 單次 CLI
            R->>S: 停止排入下一批，回收在途操作
            R-->>M: 交付本輪結果並退出
        end
    and 維護
        S->>S: 嘗試取鎖並檢查 7 天間隔
        S->>S: 符合條件時逐批掃描，收到停止訊號即收尾
    end
```

## 呼叫端與關閉行為

| 時機 | runner 的責任 |
| --- | --- |
| worker 正在執行 | 清理由獨立 task 推進。每批結束檢查取消與單調時鐘的工作期限，達上限便結束本次嘗試。清理例外只進入本機維護診斷。 |
| MCP 回傳單輪結果 | 工具呼叫直接交付 worker 結果。server 存活期間，掃描可以跨過該輪的回傳點。server 關閉時，由既有 lifespan 進入 `Runner.shutdown()`，停止排程並回收掃描。 |
| 單次 CLI 完成或收到終止訊號 | 在 `dispatch` 收尾時通知掃描停止。已提交的同步 I/O 可能要等目前的系統呼叫返回，不能用 coroutine 的取消來保證硬性退出時限。避免將整棵目錄交給一次遞迴刪除。 |
| runner 被強制終止 | process 內的掃描及執行緒一併結束，作業系統釋放鎖。下一次符合條件的呼叫重讀磁碟狀態。 |

掃描不能寫入 CLI 的 stdout、stderr、退出碼、worker 結果或 MCP 通知。既有 CLI 在 `asyncio.run(dispatch(...))` 返回後才格式化輸出，因此 CLI 的驗收應包含呼叫者收到結果、EOF 和退出碼的時機。[CLI](../../src/drydock_agents/interfaces/cli.py) · [MCP lifespan](../../src/drydock_agents/interfaces/mcp_server.py)

## 掃描範圍與並行

1. 使用建立本輪時已驗證的 browser 根目錄，預設為 `~/.drydock-agents/browser/`。同一 runner 若已有該根目錄的掃描 task，直接繼續派工。跨 runner 以根目錄下固定的鎖檔做非阻塞 `flock`；鎖檔獨立於可被原子替換的掃描紀錄。取鎖失敗就結束本次嘗試。
2. 取得鎖後讀取共用的 `last_scan_finished_at`。有效紀錄未滿 168 小時即釋放鎖；紀錄不存在、損壞或位於未來，則進行掃描。跨程序的時間戳記以 UTC 表示。
3. 只辨識根目錄直屬的 `results/`、新版 `channel-*` 與本功能的維護資料。以已開啟的父目錄描述符為基準，驗證類型、UUID 與所屬檔案系統；清理結果樹內的連結只移除連結本身。各家 harness、未知項目及舊格式資料均略過。[現有目錄操作](../../src/drydock_agents/core/browser/files.py)
4. 完整走訪後才在持鎖期間原子更新 `last_scan_finished_at`。單一輪次清理失敗可記錄後繼續，下個掃描週期再處理；根目錄列舉失敗、掃描達時限或中斷都保留原值。每次觸發最多嘗試一次。

取消時先通知在途批次停止，在該批次停止使用目錄描述符之後才關閉描述符、釋放鎖。否則其他 runner 可能在前一個執行緒仍刪檔時進入同一個目錄。重試從磁碟重新判定，已完成的刪除自然保留。若每次 CLI 的存活時間都很短，清理可能跨多次呼叫，無法保證固定日期完成。

## 輪次資料與刪除判定

新版 `BrowserRound` 為結果目錄和通道配置同一個 UUID。在結果目錄對掃描可見以前，先建立版本標記並持有不可繼承的輪次鎖，之後才發布通道。輪次控制資料與測試寫入的 `artifacts/` 分開。掃描器從任一入口找到輪次時，都必須在固定父目錄下驗證配對、取得輪次鎖並重讀狀態。[BrowserRound](../../src/drydock_agents/core/browser/round.py)

| 判定狀態 | 通道與結果的處理 |
| --- | --- |
| 另一個 runner 持有輪次鎖 | 取鎖失敗即略過，兩種資料都保留。 |
| 正常收尾，已有 `finished_at` | runner 先回收測試群組、移除通道，再以原子寫入記錄結束時間，最後解鎖。成功和失敗的結果都從結束時間起保留 14 天。 |
| runner 已退出，但測試群組仍在或狀態不明 | 保留整輪。每次 attempt 啟動前先記錄「啟動中」，啟動後記錄群組 ID，確認整組回收後才清除。只有「啟動中」或查詢群組權限不足時無從確認停止；群組 ID 被重用也會延後清理。 |
| 已確認停止，但缺少 `finished_at` | 首次確認時原子保存 `abandoned_observed_at`，移除配對的遺留通道。結果自該時間起保留 14 天，以後掃描沿用原值。 |
| 通道缺少可信配對或資料格式無法辨認 | 保留。使用者會自行處置本機的舊資料。 |

群組狀態只用於判斷是否可以刪檔。現有測試以獨立 session 啟動，即使 runner 已退出，受管群組也可能仍在寫入結果。清理器只查詢群組是否存在；測試生命週期仍由原本的 host 管理。[測試執行與群組回收](../../src/drydock_agents/core/browser/host.py)

## 中斷與驗證

結果到期後，清理器在持鎖且通道已清除的前提下，將結果原子改名至同一檔案系統內、由清理器管理的待刪目錄，再分批移除內容。下次掃描可從此目錄續刪，即使上次已刪去部分 metadata，也無須重新計算 14 天。部分刪除只會發生在待刪區，已回傳的結果路徑在改名時一次失效。

驗證時以可控制的時鐘檢查 168 小時與 14 天的邊界，並以暫停點控制並行順序。至少覆蓋兩個 repo 同時觸發、MCP 回傳時掃描仍暫停、CLI 在批次之間取消、runner 被終止但測試仍寫檔，以及改名後中斷再重試。逐項比對 CLI 輸出與 MCP 通知，確認清理狀態對 main agent 靜默。完整的外部行為見[驗收情境](README.md#驗收情境)。
