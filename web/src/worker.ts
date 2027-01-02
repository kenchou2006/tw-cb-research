// Worker 的入口。頁面是靜態資產，這裡只處理資料（/api）和債券的網址。
// /twcb 讀資料庫；/twcb/demo 是同樣的頁面，但只用虛構的示範資料
import { Hono } from 'hono';
import { trimTrailingSlash } from 'hono/trailing-slash';
import { api } from './api';
import { demoRepository } from './lib/demo-repository';
import type { Repository } from './lib/repository';

const BASE = '/twcb';

interface Env {
  Bindings: { ASSETS: { fetch(request: Request): Promise<Response> } };
  Variables: { repository: Repository };
}

const app = new Hono<Env>().basePath(BASE);

app.use(trimTrailingSlash());
app.use('/demo/api/*', (c, next) => {
  c.set('repository', demoRepository);
  return next();
});
app.route('/demo/api', api);
app.route('/api', api);

// 每一檔債券都用同一份頁面，由瀏覽器依網址的代號讀資料，所以新發行的債券不用重新建置也打得開
const SUB_PAGE = ':page{research|scenario|compare}?';
app.on('GET', [`/cb/:code/${SUB_PAGE}`, `/demo/cb/:code/${SUB_PAGE}`], (c) => {
  const url = new URL(c.req.url);
  url.pathname = url.pathname.replace(/\/cb\/[^/]+/, '/cb/_');
  return c.env.ASSETS.fetch(new Request(url, c.req.raw));
});

// 其他網址交回靜態資產，會得到 404 頁
app.all('*', (c) => c.env.ASSETS.fetch(c.req.raw));

export default app;
