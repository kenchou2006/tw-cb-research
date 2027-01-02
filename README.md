# tw-cb-research

臺灣可轉換公司債的定價偏誤研究與展示網站。

> 網站可以讀 PostgreSQL 裡的政府開放資料，也可以用虛構的示範資料執行。目前沒有可轉債行情與模型結果，也還沒有部署。

## 結構

| 路徑 | 內容 |
| --- | --- |
| `web/` | 網站與 API（Astro + Hono，目標平台為 Cloudflare Workers） |
| `db/` | PostgreSQL 資料表與測試（目標平台為 Neon），說明見 [db/README.md](db/README.md) |
| `pipeline/cb_pricing/` | 理論價、波動度、定價偏誤與情境計算（Python），說明見 [pipeline/cb_pricing/README.md](pipeline/cb_pricing/README.md) |
| `pipeline/cb_analysis/` | 影響因素、收斂、分組報酬與股債比較（Python），說明見 [pipeline/cb_analysis/README.md](pipeline/cb_analysis/README.md) |
| `pipeline/cb_angles/` | 補充角度：隱含波動度、等還本的報酬、公司還款能力與稀釋（探索性，不在計畫裡），說明見 [pipeline/cb_angles/README.md](pipeline/cb_angles/README.md) |
| `.github/workflows/` | 自動檢查 |

抓資料與計算的 Python 程式放在 `pipeline/`，每日保存開放資料的說明見 [pipeline/README.md](pipeline/README.md)。

## 在本機執行

需要 Node.js 22.23.4 以上。

```sh
cd web
npm ci
npm run dev
```

預設使用虛構的示範資料。要讀資料庫時，先套用 `db/migrations/`，再設定連線字串：

```sh
export CLOUDFLARE_HYPERDRIVE_LOCAL_CONNECTION_STRING_HYPERDRIVE='postgres://web_reader:<密碼>@localhost:5432/<資料庫>'
npm run dev
```

部署時改用 Hyperdrive，建置前以環境變數 `HYPERDRIVE_ID` 指定。資料庫出錯時網站會顯示錯誤頁，不會改用示範資料。

其他指令：`npm test`（測試；設定 `TEST_DATABASE_URL` 為本機 PostgreSQL 時會加上資料庫測試）、`npm run check`（型別檢查）、`npm run build` 後 `npm run preview`（在 Workers 執行環境預覽）。

改到 `web/` 的 PR 會自動用示範資料執行網站，截下電腦與手機的畫面，放在「網站截圖」工作的附件（保留 14 天）。

## 頁面與 API

| 頁面 | 網址 |
| --- | --- |
| 首頁：查詢、最近要留意的債券 | `/` |
| 可轉債列表（拿回本金、換成股票、市價和理論價三種檢視） | `/bonds` |
| 個別可轉債：哪天拿回錢、可以怎麼做 | `/cb/:code` |
| 個別可轉債的研究：市價和理論價 | `/cb/:code/research` |
| 改變假設 | `/cb/:code/scenario` |
| 和股票比 | `/cb/:code/compare` |
| 日期表 | `/calendar` |
| 研究結果 | `/research` |
| 方法與資料 | `/about` |

| API | 說明 |
| --- | --- |
| `GET /api/bonds` | 列表，篩選參數與列表頁相同 |
| `GET /api/bonds/:code` | 單一債券、條款、轉換價紀錄、偏誤原因與白話說明 |
| `GET /api/bonds/:code/history` | 每日指標 |
| `GET /api/bonds/:code/scenarios` | 事先算好的情境理論價 |
| `GET /api/bonds/:code/financials` | 發行公司的財務比率 |
| `GET /api/bonds/:code/checks` | 賣回兌現壓力、錯價可信度與不行動的代價 |
| `GET /api/bonds/:code/compare?range=3m\|6m\|1y` | 股債對比 |
| `GET /api/research` | 全市場偏誤、因素重要性、模型比較、收斂與分組報酬 |
| `GET /api/events?from=&to=&code=` | 事件 |

頁面的分類、顏色和圖的規則在 [web/DESIGN.md](web/DESIGN.md)。

`/api` 由 Hono 處理，其他網址交給 Astro，入口在 `web/src/fetch.ts`。頁面與 API 都透過 `web/src/lib/repository.ts` 的介面取資料，有示範資料與 PostgreSQL 兩種實作。

## 目前的完成度

已完成：

- 把每日保存的開放資料（可轉債發行資料、股票行情、財報）整理進資料表，網站從 PostgreSQL 讀取；沒有的資料標示為缺少。

下列功能的介面已完成。需要可轉債行情或模型結果的部分，目前只能用示範資料查看：

- 基礎功能：30 天內的期限（賣回日提早到 60 天）與不處理的後果、列表、篩選、排序、情境頁籤、行情與轉換指標、持有到賣回與到期的報酬、契約條款、贖回條件進度、事件行事曆、已下櫃債券。
- 研究功能的介面：理論價、定價偏誤與走勢、收斂、同類比較、SHAP 原因、研究結果頁、賣回日前後的偏誤、情境試算、可轉債與股票對比、固定句型的白話說明。
- 發行公司財務比率、資料品質與模型版本標示。
- 賣回兌現壓力：同一家公司未來 12 個月可能要付的賣回金額，與流動資產、營運資金比較。發行資料與財報齊全時可用真實資料計算。
- 錯價可信度：股價不變，改變波動度與信用利差後，理論價的範圍與偏誤方向是否一致。
- 不行動的代價：贖回條件連續達標天數、最後交易日、最後轉換日，以及不轉換每張少拿的金額。

尚未完成：

- 可轉債每日行情與歷史轉換價，需先取得授權。
- 贖回公告與贖回條款沒有開放資料，要逐檔查證後用 `pipeline/import_terms.py` 匯入。
- 用真實資料計算理論價、偏誤與情境結果。程式已能讀寫資料庫，但還缺歷史轉換價、贖回條款與信用利差；除權息從開始存檔那天累積。
- 偏誤模型、收斂檢定與分組回測的真實結果：程式已能讀寫資料庫並在網站顯示，目前只用模擬資料檢驗過。
- 連接 Neon 與部署。
- 法人買賣與集保戶數。
- 選配：以 AI 改寫白話說明，並逐一比對數字。

## 公開存放庫的規則

不要提交以下內容：

- 資料庫連線字串、API 金鑰
- 行情原始檔與付費資料
- 含個人資料的申請文件
