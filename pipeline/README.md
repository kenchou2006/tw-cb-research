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

資料由臺灣證券交易所與證券櫃檯買賣中心產製，依[政府資料開放授權條款](https://data.gov.tw/license)第 1 版利用。公開顯示時要標示來源；各資料集的 data.gov.tw 編號列在 `archive_open_data.py`。
