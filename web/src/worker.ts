// Worker 的入口。頁面是靜態資產，這裡只處理資料（/api）和債券的網址
import { Hono } from 'hono';
import { trimTrailingSlash } from 'hono/trailing-slash';
import { api } from './api';

const BASE = '/twcb';

const app = new Hono<{ Bindings: { ASSETS: { fetch(request: Request): Promise<Response> } } }>().basePath(BASE);

app.use(trimTrailingSlash());
app.route('/api', api);

// 每一檔債券都用同一份頁面，由瀏覽器依網址的代號讀資料，所以新發行的債券不用重新建置也打得開
app.get('/cb/:code/:page{research|scenario|compare}?', (c) => {
  const page = c.req.param('page');
  return c.env.ASSETS.fetch(new Request(new URL(`${BASE}/cb/_${page ? `/${page}` : ''}`, c.req.url), c.req.raw));
});

// 其他網址交回靜態資產，會得到 404 頁
app.all('*', (c) => c.env.ASSETS.fetch(c.req.raw));

export default app;
