# 資料庫

以 PostgreSQL 16 與 18 測試，目標平台為 Neon（18）。

```sh
for file in db/migrations/*.sql; do psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f "$file" || break; done
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/tests/schema_test.sql   # 測試後會回復，不留資料
```

每個 migration 只能執行一次，要依編號順序。新增檔案時，也要在 `pipeline/check_schema.py` 的 `MARKERS` 加一行，每日工作才能發現資料庫漏了它。

| 檔案 | 內容 |
| --- | --- |
| `0001_init.sql` | `core` 與 `web` |
| `0002_open_data_archive.sql` | `archive`：開放資料原文，與每日存檔用的帳號 |
| `0003_open_data_in_core.sql` | 讓缺少的欄位可以留空，新增整理資料與網站用的帳號 |
| `0004_valuation_inputs.sql` | 信用利差、無法評價的原因，與評價程式用的帳號 |
| `0005_investor_checks.sql` | 贖回公告的期限與贖回價，網站可讀流動資產與流動負債 |
| `0006_valuation_sources.sql` | 除權息、處置期間與可轉債相關重大訊息，並標示已達贖回條件的理論價 |
| `0007_study_results.sql` | 收斂係數的信賴區間與分組、其他迴歸結果，並讓評價用的帳號寫入研究結果 |
| `0008_bond_quote_details.sql` | 可轉債行情的均價、筆數與金額，高低兩組利差，並修正市場平均偏誤與賣回日前後的範圍 |

測試會暫時建立一個角色，執行的帳號需要 `CREATEROLE` 權限。

## 兩個 schema

- `core`：pipeline 寫入的完整資料，可能包含不得公開的來源。
- `web`：網站讀取的 view。只列出 `core.data_source.public_display = true` 的來源，新來源預設不公開。

帳號由 migration 建立，密碼隨機產生，連線字串從 Neon 主控台的 Connect 取得：

| 帳號 | 用途 | 權限 |
| --- | --- | --- |
| `open_data_writer` | 每日存檔 | 讀取與新增 `archive` |
| `open_data_loader` | 整理進 `core` | 讀取 `archive`，寫入 `core` 的部分資料表 |
| `valuation_writer` | 計算理論價與研究結果 | 讀取 `core`，只能寫評價與研究結果，不能發布版本 |
| `web_reader` | 網站 | 只能讀 `web` |

## 缺少的資料

不知道的值一律留空，不用預設值代替：

- `core.bond.conversion_price_known_through`：轉換價調整紀錄完整到哪一天。開放資料只有發行時的轉換價，所以這一天就是發行日，之後的轉換價與轉換價值在網站上是空的。匯入歷史轉換價時要一起更新這個欄位。
- `web.bond_daily_metric.volume`：`0` 是當日無成交，`null` 是沒有那天的可轉債行情。
- `core.stock_daily_price.adjustment_factor`：不能確定要調整多少時為 `null`，不能當成 1 來算報酬或波動度。每次有新的除權息，之前所有日子的係數都會改變。

模型結果是由多種輸入算出來的，資料庫無法自動判斷能不能公開。發布模型版本（`model_run.is_published = true`）前，要先確認所有輸入的授權都允許公開衍生結果。

## 資料表

| 分類 | 資料表 | 一列代表 |
| --- | --- | --- |
| 來源 | `data_source` | 一個資料來源與授權 |
| | `ingest_run` | 一次匯入 |
| 主檔 | `stock` | 一檔股票 |
| | `bond` | 一檔可轉債，已下櫃的也保留 |
| 條款 | `conversion_price` | 一次轉換價生效 |
| | `put_schedule` | 一個賣回日 |
| | `call_term` | 一項贖回條款 |
| | `bond_balance` | 某日的餘額 |
| | `bond_event` | 一個事件；贖回公告另有最後交易日、最後轉換日與贖回價 |
| 每日 | `bond_daily_price` | 一檔可轉債的一個交易日 |
| | `stock_daily_price` | 一檔股票的一個交易日 |
| 每季 | `company_financial` | 一家公司一季的財報 |
| 每日 | `risk_free_rate` | 某日某年期的無風險利率 |
| 事件 | `stock_ex_date` | 一檔股票的一次除權息 |
| | `stock_alert` | 一段處置期間 |
| | `bond_news` | 發行公司一則與可轉債有關的重大訊息，只當查證線索 |
| 模型 | `model_run` | 一個模型版本 |
| | `valuation` | 某版本對某日的理論價，含當時的輸入 |
| | `valuation_scenario` | 某日某種假設組合下的理論價 |
| | `deviation_prediction` | 某版本對某日偏誤的預測 |
| | `deviation_contribution` | 一個特徵的 SHAP 貢獻 |
| 研究 | `convergence_estimate` | 某期間、某樣本的收斂係數 |
| | `regression_estimate` | 某項檢定中一個變數的係數與信賴區間 |
| | `portfolio_return` | 某偏誤分組的後續報酬 |
| | `model_comparison` | 一個模型的樣本外表現 |

## 設計重點

- **轉換價依生效日保存。** 某日適用的轉換價是生效日不晚於該日的最新一列。公告日另存，讓模型只用當時已知的資訊。
- **無成交日也要有一列。** 成交量為 0 時收盤價必須是空值，參考價存在另一欄。
- **股價存原始值與還原係數。** 轉換價值用原始股價，報酬與波動度用還原股價。
- **每種模型同時只發布一個版本。** 重算時可以保留舊版本，切換後網站才會改變。
- **已減少比例不等於已轉換比例。** 只有餘額時，分不出轉換、賣回與買回。

## 匯入時要注意

股票行情、財報與重大訊息的開放資料只提供最新一期，發行資料只列目前狀態。匯入程式要每天保存快照，錯過的資料不能假設之後補得回來。

## 待確認

- 政府開放資料的發行資料只有「發行時轉換價格」，歷次轉換價需要其他來源。
- 可轉債每日行情需先取得授權，才能匯入並設為公開。
- 發行資料中有些列沒有債券代碼，無法放進以代碼為主鍵的 `bond`，匯入時應計入 `ingest_run.rows_rejected`。
