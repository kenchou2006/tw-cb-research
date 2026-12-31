# 資料處理

## 每日保存開放資料

股票行情與財報的政府開放資料只提供最新一期，`archive_open_data.py` 每天保存一份到 Neon，讓歷史從啟用日開始累積。

```sh
pip install -r pipeline/requirements-dev.txt
python pipeline/archive_open_data.py --dry-run          # 只檢查來源，不寫入
DATABASE_URL=... python pipeline/archive_open_data.py   # 寫入
TEST_DATABASE_URL=postgresql://postgres@localhost/postgres python -m pytest pipeline/tests/test_archive_open_data.py   # 只能用本機資料庫
```

`.github/workflows/archive-open-data.yml` 每天在臺灣時間 08:17 與 20:17 執行。在 main 以外的分支修改相關檔案時，只會測試與檢查來源。

| 內容 | 何時存一份 |
| --- | --- |
| 上市、上櫃股票每日行情 | 每個交易日；同一天的資料若被更正，另存一版 |
| 上市、上櫃資產負債表與綜合損益表（各六個業別） | 內容有變時；只有出表日期不同不算 |
| 可轉債發行資料（含目前餘額） | 內容有變時 |

## 首次設定

1. 對 Neon 執行 `db/migrations/0002_open_data_archive.sql`。
2. 在 Neon 主控台的專案頁按 Connect，Role 選 `open_data_writer`，複製連線字串。它只能讀取和新增存檔，不能修改或刪除。
3. 在 GitHub 存放庫的 Settings → Secrets and variables → Actions 新增 `OPEN_DATA_DATABASE_URL`，貼上連線字串。

## 查詢

每一份是一列，`body` 是來源原文。例如取出上市行情每個交易日的最新版本：

```sql
select s.data_date, q->>'Code' as stock_id, q->>'ClosingPrice' as close
from (
  select distinct on (data_date) data_date, body
  from archive.open_data_snapshot
  where dataset = 'quotes_twse'
  order by data_date, revision desc
) s, json_array_elements(s.body) q
where q->>'Code' = '2330';
```

`fetched_at` 是抓取時間，可以用來確認某一天能看到哪些資料，避免模型用到未來資訊。

## 使用資料前要知道的事

- 只能往後累積，無法補回啟用日以前的資料。連續多次失敗，漏掉的交易日也補不回來。
- 上市財報的保險業欄位名稱與公開下載檔不同，例如 API 的「營業收入」在下載檔是「保險服務結果」。使用保險業資料前要先核對。
- 沒有公司的業別，來源會回傳一列空白，不會存檔。
- 公開存放庫連續 60 天沒有活動時，GitHub 會停用排程，需要到 Actions 頁面重新啟用。

## 整理進網站資料表

`load_open_data.py` 把存檔整理進 `core`，網站由 `web` 的 view 讀取。它只讀存檔，不連來源；沒有新的存檔時不做任何事。

```sh
DATABASE_URL=... python pipeline/load_open_data.py          # 只處理新的存檔
DATABASE_URL=... python pipeline/load_open_data.py --all    # 改過轉換規則後，全部重新處理
TEST_DATABASE_URL=postgresql://postgres@localhost/postgres python -m pytest pipeline/tests/test_load_open_data.py   # 只能用本機資料庫
```

- 只收公開發行的可轉債與它們的發行公司，略過私募債與交換公司債。交換公司債換的是別家公司的股票，來源沒有欄位可以區分，所以用代號清單 `EXCHANGEABLE` 排除；簡稱帶「E1」這類編號的新債券也會先略過，並在執行紀錄提醒核對。
- 格式不對的列會退回並記在 `core.ingest_run`；退回超過 5%，或一次少了超過 20% 的債券時，視為來源異常，那一份存檔整批不匯入，記為失敗，之後的日期照常處理。
- 失敗的存檔不會自動重試。改好轉換規則後用 `--all` 重新處理；連線中斷不算失敗，下次會再試。
- 來源不再列出的債券會標為下櫃，日期是第一次發現消失的資料日期，實際下櫃日可能較早。
- 財報的 `published_date` 是第一次抓到那組數字的日期，不是公司的公布日。
- 保險業、金控業與銀行業的營業收入和營業利益留空，因為來源欄位錯位或沒有對應欄位。
- 來源沒有可轉債行情、轉換價調整紀錄、除權息、贖回條件與到期贖回價，這些欄位都留空。

`.github/workflows/load-open-data.yml` 在每次存檔成功後執行。首次設定：

1. 對 Neon 依序執行 `db/migrations/` 裡還沒執行過的檔案。
2. 在 Neon 主控台按 Connect，Role 選 `open_data_loader`，複製連線字串。
3. 在 GitHub 存放庫的 Settings → Secrets and variables → Actions 新增 `OPEN_DATA_LOADER_URL`，貼上連線字串。

資料由臺灣證券交易所與證券櫃檯買賣中心產製，依[政府資料開放授權條款](https://data.gov.tw/license)第 1 版利用。公開顯示時要標示來源；各資料集的 data.gov.tw 編號列在 `archive_open_data.py`。
