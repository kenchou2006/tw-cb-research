import { expect, it, vi } from 'vitest';
import worker from '../src/worker';
import { env } from './cloudflare-workers';

/** 代替靜態資產：回應收到的網址，看得出交給哪一頁 */
const ASSETS = { fetch: async (request: Request) => new Response(new URL(request.url).pathname, { status: 200 }) };
const get = (path: string) => worker.request(`https://zhiu.dev${path}`, { redirect: 'manual' }, { ASSETS });

it.each([
  ['/twcb/cb/DEMO01', '/twcb/cb/_'],
  ['/twcb/cb/11011', '/twcb/cb/_'],
  ['/twcb/cb/DEMO01?cost=98.5', '/twcb/cb/_'],
  ['/twcb/cb/DEMO01/research', '/twcb/cb/_/research'],
  ['/twcb/cb/DEMO01/scenario?stock=0.1', '/twcb/cb/_/scenario'],
  ['/twcb/cb/DEMO01/compare', '/twcb/cb/_/compare'],
  ['/twcb/demo/cb/DEMO01', '/twcb/demo/cb/_'],
  ['/twcb/demo/cb/DEMO01/scenario?stock=0.1', '/twcb/demo/cb/_/scenario'],
  // 沒有這一頁，交回原本的網址，由靜態資產回 404
  ['/twcb/cb/DEMO01/nope', '/twcb/cb/DEMO01/nope'],
])('%s 用 %s 的頁面', async (path, page) => {
  expect(await (await get(path)).text()).toBe(page);
});

it('債券網址結尾多一條斜線時轉址，並保留參數', async () => {
  const response = await worker.request('https://zhiu.dev/twcb/cb/DEMO01/?cost=98.5', {}, { ASSETS: { fetch: async () => new Response(null, { status: 404 }) } });
  expect(response.status).toBe(301);
  expect(response.headers.get('location')).toBe('https://zhiu.dev/twcb/cb/DEMO01?cost=98.5');
});

it('示範版的資料在 /twcb/demo/api，標明是示範資料', async () => {
  const response = await get('/twcb/demo/api/market');
  expect(response.headers.get('content-type')).toContain('application/json');
  expect(response.headers.get('cache-control')).toBe('public, max-age=300');
  const { meta, data } = (await response.json()) as any;
  expect(meta.isDemo).toBe(true);
  expect(data.bonds.some(({ bond }: any) => bond.delistedDate)).toBe(true);
  expect(data.events.every((event: any) => (event.endDate ?? event.startDate) >= meta.dataDate)).toBe(true);
});

it.each(['/meta', '/market', '/bonds', '/bonds/DEMO01', '/research'])('還沒接資料庫時 /twcb/api%s 不給任何資料', async (path) => {
  const response = await get(`/twcb/api${path}`);
  expect(response.status).toBe(503);
  expect(response.headers.get('cache-control')).toBe('no-store');
  expect(await response.json()).toEqual({ error: 'no_database' });
});

it('接了資料庫以後，示範版仍然只用示範資料；資料庫出錯時也不會拿示範資料代替', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  env.HYPERDRIVE = { connectionString: 'postgres://nobody:secret@127.0.0.1:1/none' };
  expect((await get('/twcb/demo/api/bonds')).status).toBe(200);
  const response = await get('/twcb/api/bonds');
  expect(response.status).toBe(500);
  expect(await response.json()).toEqual({ error: 'internal_error' });
  delete env.HYPERDRIVE;
});

it('沒有的債券回 404，而且不快取', async () => {
  const response = await get('/twcb/demo/api/bonds/NOPE');
  expect(response.status).toBe(404);
  expect(response.headers.get('cache-control')).toBe('no-store');
});
