# 資料處理

## 每日保存開放資料

股票行情與財報的政府開放資料只提供最新一期，`archive_open_data.py` 每天保存一份到 Neon，讓歷史從啟用日開始累積。

```sh
pip install -r pipeline/requirements-dev.txt
python pipeline/archive_open_data.py --dry-run          # 只檢查來源，不寫入
DATABASE_URL=... python pipeline/archive_open_data.py   # 寫入
TEST_DATABASE_URL=postgresql://postgres@localhost/postgres python -m pytest pipeline/tests/test_archive_open_data.py   # 只能用本機資料庫
```

`.github/workflows/archive-open-data.yml` 每天在臺灣時間 08:17、14:17 與 20:17 執行。在 main 以外的分支修改相關檔案時，會在暫時的資料庫把存檔與整理完整跑一次，並列出每份資料的大小，不會寫入 Neon。
每次存檔後會印出資料庫大小，超過免費方案上限（1 GB）的八成時顯示提醒。

每次存檔後也會用報酬指數列出的交易日，核對有沒有漏掉行情。最近 7 天有漏時，這次執行會標為失敗，GitHub 會寄通知。來源在下一個交易日收盤前仍是前一天的行情，這段時間重新執行還補得回來；過了就補不回來，之後只留提醒。

| 內容 | 何時存一份 |
| --- | --- |
| 上市、上櫃股票每日行情 | 每個交易日；同一天的資料若被更正，另存一版 |
| 上市、上櫃資產負債表與綜合損益表（各六個業別） | 內容有變時；只有出表日期不同不算 |
| 可轉債發行資料（含目前餘額） | 內容有變時 |
| 可轉債月底保管張數與集保戶數（集保結算所） | 每月一份；同一個月的資料若被更正，另存一版 |
| 除權息預告（上市、上櫃）與除權息計算結果（上櫃） | 內容有變時 |
| 上市、上櫃公司每日重大訊息 | 內容有變時 |
| 處置股票、注意股票（上市只有累計次數異常者）、上市暫停交易 | 內容有變時 |
| 加權與櫃買報酬指數（當月每日） | 內容有變時 |
| 融資融券餘額（上市）、融券與借券賣出餘額（上櫃） | 內容有變時 |

每個交易日合計約 0.5 MB，財報全部更新一次約 0.6 MB；2027 年 1 月到 10 月估計約 200 MB。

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

- 只能往後累積，無法補回啟用日以前的資料。連續多次失敗，漏掉的交易日也補不回來，所以收到失敗通知要當天處理。
- 上市財報的保險業欄位名稱與公開下載檔不同，例如 API 的「營業收入」在下載檔是「保險服務結果」。使用保險業資料前要先核對。
- 沒有公司的業別，來源會回傳一列空白，不會存檔。
- 除權息、重大訊息、處置、注意、停復牌、指數與融資融券的 `data_date` 是抓取當天的臺灣日期，不是事件或交易日期；事件日期在原文裡。
- 集保月資料的 `data_date` 是資料月份的最後一天，但來源在次月 10 日（遇假日順延）才公布。模型能不能使用要看 `fetched_at`，不能看 `data_date`。戶數不含融資融券擔保品的持有人。
- 上市融資融券餘額的來源沒有日期。前一天的「今日餘額」應等於隔天的「前日餘額」，使用前要用這個關係對出交易日。
- 上市的除權息只有預告，參考價要自己算；減資與面額變更不在預告裡。
- 重大訊息可以找到部分轉換價調整與贖回公告，但公司不一定用重大訊息公告，所以找不到不代表沒有。
- 公開存放庫連續 60 天沒有提交時，GitHub 會停用排程，需要到 Actions 頁面重新啟用。滿 50 天時存檔會標為失敗來提醒，提交任何更新就能避免。

### 補上先前手動保存的檔案

每日存檔開始前手動保存的原文，可以用 `import_saved.py` 匯入，會保留原本的抓取時間。資料夾的格式寫在程式開頭。

```sh
python pipeline/import_saved.py 資料夾 --check             # 只檢查列數、日期與雜湊
DATABASE_URL=... python pipeline/import_saved.py 資料夾     # 已有同一天或更新的版本時略過
```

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

### 除權息、處置、重大訊息與利率

`load_events.py` 接在 `load_open_data.py` 之後執行，把可轉債發行公司的事件整理進 `core`，並重算還原係數。

- **還原係數**：最新一天是 1，往回遇到除權息就累乘「參考價 ÷ 前一日收盤價」。上櫃用公布的參考價，上市依預告的股利與配股率計算。
- **不能確定時留空**：金額還沒公布、股價跳動超過漲跌幅限制卻沒有對應事件（例如減資），或停止成交超過 5 個交易日，更早的日子都不還原，也就不會用來估計波動度。
- 5 個交易日以內就恢復交易、幅度又在 10% 以內的減資看不出來，正式計算前要對照重大訊息。
- **無風險利率**：每月用央行 1 年期與 2 年期定存單、10 年期公債次級市場利率，其他年限線性內插。3 年期與 5 年期公債只有發行的月份才有數字，所以不用。這是目前的選擇，方法定案前可以再改。利率次月才公布，從隔兩個月的第一天起才使用。
- `core.bond_news` 只放主旨提到轉換公司債、轉換價、減資或面額的重大訊息，是查證的線索，不會自動改轉換價或贖回公告。

`.github/workflows/load-open-data.yml` 在每次存檔後執行，最後用 `check_schema.py` 確認每個 migration 都執行過，有缺少會列出檔名。首次設定：

1. 對 Neon 依序執行 `db/migrations/` 裡還沒執行過的檔案。
2. 在 Neon 主控台按 Connect，Role 選 `open_data_loader`，複製連線字串。
3. 在 GitHub 存放庫的 Settings → Secrets and variables → Actions 新增 `OPEN_DATA_LOADER_URL`，貼上連線字串。

## 匯入人工查證的條款

到期贖回價、贖回條款與歷次轉換價沒有開放資料，要逐檔查發行辦法與公告，填進兩個 CSV 再匯入。欄位說明在 `import_terms.py` 開頭。

```sh
python pipeline/import_terms.py 條款.csv 轉換價.csv --check           # 只檢查，不連資料庫
DATABASE_URL=... python pipeline/import_terms.py 條款.csv 轉換價.csv   # 檢查後寫入
```

- 任何一列有問題就全部不寫入，並列出每個問題在第幾列。
- 會和開放資料的發行日、發行時轉換價與到期日核對，不一致就停止。
- 確定沒有贖回條款時，五個贖回欄位都留空；還沒查證的債券不要放進檔案。
- 重新匯入會取代同一檔債券先前的內容。
- 來源預設不公開，所以轉換價調整過的債券，從調整日起網站不顯示轉換價值與理論價。確認可以公開後，執行
  `update core.data_source set public_display = true where source_id = 'manual_terms';`。
- `.gitignore` 已排除 CSV，不會進公開存放庫。
- 執行帳號要能修改 `core.bond`，請用資料庫擁有者的連線字串，在自己的電腦執行。

## 匯入可轉債行情與信用利差

取得授權的可轉債行情，以及和老師決定好的信用利差，各整理成一個 CSV 再匯入。欄位說明在 `import_market.py` 開頭。

```sh
python pipeline/import_market.py quotes 行情.csv --check                                      # 只檢查，不連資料庫
DATABASE_URL=... python pipeline/import_market.py quotes 行情.csv --license "授權單位、範圍與期限"
DATABASE_URL=... python pipeline/import_market.py spreads 利差.csv
```

- 沒有成交的日子也要有一列，成交張數填 0、價格留空；參考價填在自己的欄位，不能當成成交價。
- 會檢查價格是否在最高與最低價之間，以及成交金額和張數的單位是否相符。
- 行情來源預設不公開，網站不顯示原始行情與由它算出的偏誤。
- 利差可以有 `base`、`low`、`high` 三組，分別用 `value_bonds.py --spread-set` 與 `run_study.py --spread-set` 計算。
- 執行帳號請用資料庫擁有者的連線字串，在自己的電腦執行。
- 只能匯入已經在 `core.bond` 裡的債券。研究計畫方案一需要的已下櫃債券、歷史股價與財報，要等確定授權資料庫的匯出格式後再寫匯入程式。

## 計算理論價

`value_bonds.py` 讀取 `core` 的條款、股價、利率與信用利差，把理論價寫入 `core.valuation`，情境結果寫入 `core.valuation_scenario`。評價方法見 [cb_pricing/README.md](cb_pricing/README.md)。

```sh
pip install -r pipeline/requirements.txt -r pipeline/requirements-pricing.txt
DATABASE_URL=... python pipeline/value_bonds.py                                        # 最新的交易日
DATABASE_URL=... python pipeline/value_bonds.py --start 2026-01-01 --end 2026-06-30     # 回補；中斷後重新執行會接續
DATABASE_URL=... python pipeline/value_bonds.py --recompute                             # 輸入資料更正後重算
DATABASE_URL=... python pipeline/value_bonds.py --volatility-days 60                    # 研究計畫方案二的基準；與 120 日的結果分開存
DATABASE_URL=... python pipeline/value_bonds.py --spread-set low                        # 改用較低的一組利差；高、低兩組各執行一次，結果分開存
DATABASE_URL=... python pipeline/value_bonds.py --start ... --end ... --volatility-lag 20            # 收斂檢定的對照：改用 20 個交易日前的波動度，60 日另外執行一次
DATABASE_URL=... python pipeline/value_bonds.py --start ... --end ... --model ayache                 # 改用第二個公式，見「比較兩個理論價公式」
```

目前只用編造的資料測試過。**真實債券還不能評價**，因為部分輸入還沒有資料，也還沒有設定排程：

| 需要的輸入 | 資料表 | 目前的來源 |
| --- | --- | --- |
| 評價日前 121 個（或 61 個）交易日的股價與還原係數 | `core.stock_daily_price` | 每日存檔開始後累積 |
| 轉換價調整紀錄，且 `conversion_price_known_through` 涵蓋評價日 | `core.conversion_price`、`core.bond` | `import_terms.py`，或授權資料庫 |
| 到期贖回價 | `core.bond` | `import_terms.py`，或授權資料庫 |
| 贖回條款，`call_terms_known` 為 true | `core.call_term`、`core.bond` | `import_terms.py`，或授權資料庫 |
| 62 天內的無風險利率 | `core.risk_free_rate` | 每日存檔（中央銀行，每月更新） |
| 信用利差 | `core.credit_spread` | `import_market.py`；要先決定分級方式與三組利差的數值 |

- 情境結果只保留每檔最新一天（45 種）與每月最後一個交易日（股價不變的 9 種，用來判斷偏誤是否穩定）。
- 情境裡的信用利差最低降到 0。利差不到 1 個百分點的債券，「減 1 個百分點」實際上是降到 0。
- 缺少任何一項就不評價，不用預設值代替，原因記在 `core.valuation_skip`。
- 只使用評價日當時已知的資料，之後的轉換價、利差與利率不影響較早的結果。
- 尚不支援有票息的債券與多段贖回條款；流通餘額低於一成的贖回條款與停止轉換期間不列入計算。
- 交易日取自所有股票的資料。某一天若所有股票都漏抓，程式無法察覺，會影響波動度。
- 新的模型版本預設不公開。確認輸入的授權後，再由管理者把 `core.model_run.is_published` 設為 true。
- 評價方法改變時，要更新程式裡的 `MODEL_VERSION`（主要公式）或 `SECOND_VERSION`（第二個公式）。
- 執行帳號是 `valuation_writer`，由 `0004_valuation_inputs.sql` 建立，不能修改輸入或發布版本。

計算量與空間（實測每筆約 0.1 秒、170 bytes）：

| | 方案二（約 380 檔、7 個月） | 方案一（約 940 檔、6 年） |
| --- | --- | --- |
| 一組設定的筆數 | 約 5 萬 | 最多約 45 萬 |
| 四核心計算時間 | 約 20 分鐘 | 約 3 小時 |
| 一組設定佔用空間 | 約 10 MB | 約 75 MB |

研究要跑 8 組左右（基準、60 與 250 日波動度、落後 20 與 60 日、高低兩組利差、第二個公式）。第二個公式每筆約多花四成時間。方案一全部放進 Neon 會接近免費方案的 1 GB，
所以請在自己電腦的 PostgreSQL 計算，Neon 只放基準那一組。

## 估計研究結果

`run_study.py` 讀取可轉債行情與 `value_bonds.py` 的理論價，計算影響因素、收斂、分組報酬、股債參與程度與偏誤模型，寫回 `core`，由網站的研究頁顯示。方法見 [cb_analysis/README.md](cb_analysis/README.md)。

```sh
pip install -r pipeline/requirements.txt -r pipeline/requirements-analysis.txt
DATABASE_URL=... python pipeline/run_study.py --train-end 2027-07-31 --validation-end 2027-08-31
DATABASE_URL=... python pipeline/run_study.py --train-end 2027-07-31 --validation-end 2027-08-31 --volatility-days 60   # 換一組理論價重做
DATABASE_URL=... python pipeline/run_study.py --train-end 2027-07-31 --validation-end 2027-08-31 --model ayache         # 用第二個公式的理論價重做
```

- **測試期只能用一次。** 模型定案前不要加 `--final`；不加時不會計算測試期的模型比較。
- 沒有可轉債行情的日子不列入，因為不知道有沒有成交；所以取得行情授權前不能執行。
- 主分析排除沒有成交、沒有理論價與已達贖回條件的日子，規則在 `cb_analysis/panel.py`。
- 樣本不足或變數沒有變動時略過那一項，並在畫面印出原因，不用其他數字代替。
- 「波動度固定在期初」的檢定要先用同樣的波動度日數執行 `value_bonds.py --volatility-lag 20` 與 `--volatility-lag 60`，否則略過。
- 以成交均價、成交筆數與參考價做的檢定，行情檔有那些欄位才會計算。
- 還不能做的檢定：產業別、公司市值、市場報酬與 TCRI（前三項的原始資料可由開放資料取得，尚未整理；TCRI 要授權）。
- 每次執行都是新的版本，預設不公開；全部成功才寫入。
- 執行帳號是 `valuation_writer`。

## 比較兩個理論價公式

主要公式是 Tsiveriotis–Fernandes，研究結論以它為準。第二個公式是 Ayache–Forsyth–Vetzal（2003）違約模型，只用來檢查結論會不會因公式而變。

```sh
# 1. 兩個公式各算一次理論價，日期與其他設定要相同
DATABASE_URL=... python pipeline/value_bonds.py --start ... --end ... --volatility-days 60
DATABASE_URL=... python pipeline/value_bonds.py --start ... --end ... --volatility-days 60 --model ayache
# 2. 兩組理論價各做一次研究
DATABASE_URL=... python pipeline/run_study.py --train-end ... --validation-end ... --volatility-days 60
DATABASE_URL=... python pipeline/run_study.py --train-end ... --validation-end ... --volatility-days 60 --model ayache
# 3. 比較，只讀取不寫入
DATABASE_URL=... python pipeline/compare_formulas.py --volatility-days 60
```

第 3 步會列出：理論價相差幾元（依轉換價值分組）、平均偏誤相差多少、偏誤正負號相同的比例、同一天各債券的偏誤排序是否相近，以及各假設主要檢定的方向是否一致。還沒有行情時也能先看理論價的差距。

第二個公式多兩個設定，記在 `core.model_run.parameters`，不同設定的結果分開存。**預設值是暫定的，要和指導老師決定：**

| 選項 | 意思 | 暫定值 |
| --- | --- | --- |
| `--recovery` | 違約時拿回面額的比例 | 0.4 |
| `--stock-drop` | 違約時股價下跌的比例 | 0.3 |

這兩個設定會影響結果。用編造的合約試算（剩 2.6 年、1.1 年後可用 101 元賣回、波動度 35%、利差 2 個百分點、轉換價值 60 至 120 元），第二個公式減主要公式的差距是：

| 回收率 | 股價跌幅 | 差距（每百元面額） |
| --- | --- | --- |
| 0 | 0.3 | +0.5 至 +1.0 元 |
| 0.4 | 0 | +0.6 至 +0.9 元 |
| 0.4 | 0.3 | +0.1 至 +0.2 元 |
| 0.4 | 0.6 | −0.3 至 0 元 |
| 0.4 | 1 | +0.3 至 +0.7 元 |
| 0.6 | 0.3 | −0.4 至 −0.1 元 |

- 兩個公式用同一個信用利差。第二個公式把它換算成違約的機率：利差 ÷（1 − 回收率），所以回收率愈高，換算出的違約機率也愈高。利差是 0 時兩個公式相同。
- 設定要在看到正式結果以前決定，不能挑差距小或結論好看的那一組。
- `compare_formulas.py` 的執行帳號請用資料庫擁有者，因為 `valuation_writer` 不能讀取迴歸結果；程式會把連線設成唯讀。
- 只比較兩個公式都有結果、而且輸入相同的日子；更正資料後兩組都要用 `--recompute` 重算。
- 主要公式定案以前，兩個公式都不要加 `--final`。
- 網站只放主要公式的版本，不要把第二個公式的 `is_published` 設為 true。

資料由臺灣證券交易所與證券櫃檯買賣中心產製，依[政府資料開放授權條款](https://data.gov.tw/license)第 1 版利用。公開顯示時要標示來源；各資料集的 data.gov.tw 編號列在 `archive_open_data.py`。
