# tw-cb-research

臺灣可轉換公司債的定價偏誤研究與展示網站。

> 網站目前只有虛構的示範資料，還沒有接上資料庫，也還沒有評價模型。

## 結構

| 路徑 | 內容 |
| --- | --- |
| `web/` | 網站與 API（Astro + Hono，目標平台為 Cloudflare Workers） |
| `db/` | PostgreSQL 資料表與測試（目標平台為 Neon），說明見 [db/README.md](db/README.md) |
| `.github/workflows/` | 自動檢查 |

抓資料與計算的 Python 程式之後會放在 `pipeline/`。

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
| 事件行事曆 | `/calendar` |
| 方法與資料 | `/about` |

| API | 說明 |
| --- | --- |
| `GET /api/bonds` | 列表，篩選參數與列表頁相同 |
| `GET /api/bonds/:code` | 單一債券、轉換價紀錄與偏誤原因 |
| `GET /api/bonds/:code/history` | 每日指標 |
| `GET /api/bonds/:code/compare?range=3m\|6m\|1y` | 股債對比 |
| `GET /api/events?from=&to=&code=` | 事件 |

`/api` 由 Hono 處理，其他網址交給 Astro，入口在 `web/src/fetch.ts`。頁面與 API 都透過 `web/src/lib/repository.ts` 的介面取資料；接上 Neon 時新增一個實作並換掉該檔的匯出即可。

## 公開存放庫的規則

不要提交以下內容：

- 資料庫連線字串、API 金鑰
- 行情原始檔與付費資料
- 含個人資料的申請文件
