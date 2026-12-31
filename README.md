# tw-cb-research

臺灣可轉換公司債的定價偏誤研究與展示網站。

> 網站目前只有虛構的示範資料，還沒有接上資料庫。評價程式已完成，但還沒有用過真實行情，也還沒接到網站。

## 結構

| 路徑 | 內容 |
| --- | --- |
| `web/` | 網站與 API（Astro + Hono，目標平台為 Cloudflare Workers） |
| `db/` | PostgreSQL 資料表與測試（目標平台為 Neon），說明見 [db/README.md](db/README.md) |
| `pipeline/cb_pricing/` | 理論價、波動度、定價偏誤與情境計算（Python），說明見 [pipeline/cb_pricing/README.md](pipeline/cb_pricing/README.md) |
| `.github/workflows/` | 自動檢查 |

抓資料與計算的 Python 程式放在 `pipeline/`，每日保存開放資料的說明見 [pipeline/README.md](pipeline/README.md)。

## 在本機執行

需要 Node.js 22.23.4 以上。

```sh
cd web
npm ci
npm run dev
```

其他指令：`npm test`（測試）、`npm run check`（型別檢查）、`npm run build` 後 `npm run preview`（在 Workers 執行環境預覽）。

## 頁面與 API

| 頁面 | 網址 |
| --- | --- |
| 可轉債列表 | `/` |
| 個別可轉債 | `/cb/DEMO01` |
| 股債對比 | `/cb/DEMO01/compare` |
| 情境試算 | `/cb/DEMO01/scenario` |
| 事件行事曆 | `/calendar` |
| 研究結果 | `/research` |
| 方法與資料 | `/about` |

| API | 說明 |
| --- | --- |
| `GET /api/bonds` | 列表，篩選參數與列表頁相同 |
| `GET /api/bonds/:code` | 單一債券、條款、轉換價紀錄、偏誤原因與白話說明 |
| `GET /api/bonds/:code/history` | 每日指標 |
| `GET /api/bonds/:code/scenarios` | 事先算好的情境理論價 |
| `GET /api/bonds/:code/financials` | 發行公司的財務比率 |
| `GET /api/bonds/:code/compare?range=3m\|6m\|1y` | 股債對比 |
| `GET /api/research` | 全市場偏誤、因素重要性、模型比較、收斂與分組報酬 |
| `GET /api/events?from=&to=&code=` | 事件 |

`/api` 由 Hono 處理，其他網址交給 Astro，入口在 `web/src/fetch.ts`。頁面與 API 都透過 `web/src/lib/repository.ts` 的介面取資料；接上 Neon 時新增一個實作並換掉該檔的匯出即可。

## 目前的完成度

已完成（使用虛構示範資料）：

- 基礎功能：列表、篩選、排序、情境頁籤、行情與轉換指標、持有到賣回與到期的報酬、契約條款、贖回條件進度、事件行事曆、已下櫃債券。
- 研究功能的介面：理論價、定價偏誤與走勢、收斂、同類比較、SHAP 原因、研究結果頁、賣回日前後的偏誤、情境試算、可轉債與股票對比、固定句型的白話說明。
- 發行公司財務比率、資料品質與模型版本標示。

尚未完成：

- 把每日保存的政府開放資料（股票行情、可轉債發行資料、財報）轉進網站資料表。
- 可轉債每日行情與歷史轉換價，需先取得授權。
- 把評價程式接上資料庫，用真實資料計算理論價、偏誤與情境結果。
- 偏誤模型、收斂檢定與分組回測的實際計算。
- 連接 Neon 與部署。
- 法人買賣與集保戶數。
- 選配：以 AI 改寫白話說明，並逐一比對數字。

## 公開存放庫的規則

不要提交以下內容：

- 資料庫連線字串、API 金鑰
- 行情原始檔與付費資料
- 含個人資料的申請文件
