import { expect, it } from 'vitest';
import worker from '../src/worker';

const get = async (path: string) => {
  const response = await worker.request(`https://zhiu.dev/twcb/demo/api${path}`);
  return { status: response.status, body: (await response.json()) as any };
};

it('列表標明為示範資料', async () => {
  const { status, body } = await get('/bonds?tab=put');
  expect(status).toBe(200);
  expect(body.meta.isDemo).toBe(true);
  expect(body.data.length).toBeGreaterThan(0);
});

it.each([
  ['/bonds?sort=bad', 400],
  ['/bonds/DEMO01', 200],
  ['/bonds/DEMO01/history', 200],
  ['/bonds/DEMO01/compare?range=6m', 200],
  ['/bonds/DEMO01/compare?range=toString', 400],
  ['/bonds/DEMO01/scenarios', 200],
  ['/bonds/DEMO01/financials', 200],
  ['/bonds/NOPE/scenarios', 404],
  ['/bonds/NOPE/financials', 404],
  ['/bonds/NOPE', 404],
  ['/bonds/NOPE/history', 404],
  ['/research', 200],
  ['/events?from=2027-01-01&to=2027-01-31', 200],
  ['/events?from=2027-02-30', 400],
  ['/unknown', 404],
])('%s 回應 %i', async (path, status) => {
  expect((await get(path)).status).toBe(status);
});
