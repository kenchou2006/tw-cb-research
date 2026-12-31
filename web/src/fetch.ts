import { pages } from 'astro/hono';
import { Hono } from 'hono';
import { api } from './api';

const app = new Hono();

// pages() 一定會回應，所以 /api 要先註冊
app.route('/api', api);
app.use(pages());

export default app;
