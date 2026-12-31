import { Hono } from 'hono';
import { compareSeries, parseRange, sliceRange } from './lib/compare';
import { isIsoDate } from './lib/dates';
import { applyListQuery, parseListQuery } from './lib/list-query';
import { untradedRatio } from './lib/metrics';
import { describeBond } from './lib/narrative';
import { repository } from './lib/repository';

export const api = new Hono();

api.get('/health', (c) => c.json({ ok: true }));

api.get('/meta', async (c) => c.json(await repository.getMeta()));

api.get('/bonds', async (c) => {
  const { query, errors } = parseListQuery(new URL(c.req.url).searchParams);
  if (errors.length > 0) return c.json({ error: 'invalid_query', details: errors }, 400);
  const [meta, all] = await Promise.all([repository.getMeta(), repository.listBonds()]);
  return c.json({ meta, data: applyListQuery(all, query, meta.dataDate) });
});

api.get('/bonds/:code', async (c) => {
  const code = c.req.param('code');
  const summary = await repository.getBond(code);
  if (!summary) return c.json({ error: 'bond_not_found' }, 404);
  const [meta, history, conversionPrices, callTerms, explanation] = await Promise.all([
    repository.getMeta(),
    repository.getHistory(code),
    repository.getConversionPrices(code),
    repository.getCallTerms(code),
    repository.getExplanation(code),
  ]);
  const narrative = describeBond(summary, explanation);
  const quality = {
    tradingDays: history.length,
    untradedRatio: untradedRatio(history),
    untradedRatio60: untradedRatio(history, 60),
  };
  return c.json({ meta, data: { ...summary, quality, conversionPrices, callTerms, explanation, narrative } });
});

api.get('/bonds/:code/history', async (c) => {
  const code = c.req.param('code');
  if (!(await repository.getBond(code))) return c.json({ error: 'bond_not_found' }, 404);
  const [meta, data] = await Promise.all([repository.getMeta(), repository.getHistory(code)]);
  return c.json({ meta, data });
});

api.get('/bonds/:code/scenarios', async (c) => {
  const code = c.req.param('code');
  if (!(await repository.getBond(code))) return c.json({ error: 'bond_not_found' }, 404);
  const [meta, data] = await Promise.all([repository.getMeta(), repository.getScenarios(code)]);
  return c.json({ meta, data });
});

api.get('/bonds/:code/financials', async (c) => {
  const summary = await repository.getBond(c.req.param('code'));
  if (!summary) return c.json({ error: 'bond_not_found' }, 404);
  const [meta, data] = await Promise.all([repository.getMeta(), repository.getFinancials(summary.bond.stockId)]);
  return c.json({ meta, data });
});

api.get('/bonds/:code/compare', async (c) => {
  const code = c.req.param('code');
  if (!(await repository.getBond(code))) return c.json({ error: 'bond_not_found' }, 404);
  const range = parseRange(c.req.query('range'));
  if (!range) return c.json({ error: 'invalid_query', details: ['range'] }, 400);
  const [meta, history] = await Promise.all([repository.getMeta(), repository.getHistory(code)]);
  return c.json({ meta, data: compareSeries(sliceRange(history, range)) });
});

api.get('/events', async (c) => {
  const from = c.req.query('from');
  const to = c.req.query('to');
  const invalid = Object.entries({ from, to })
    .filter(([, value]) => value !== undefined && !isIsoDate(value))
    .map(([name]) => name);
  if (invalid.length > 0) return c.json({ error: 'invalid_query', details: invalid }, 400);
  const [meta, data] = await Promise.all([
    repository.getMeta(),
    repository.listEvents({ from, to, code: c.req.query('code') }),
  ]);
  return c.json({ meta, data });
});

api.get('/research', async (c) => {
  const [meta, marketDeviation, factorImportance, putWindow, study] = await Promise.all([
    repository.getMeta(),
    repository.getMarketDeviation(),
    repository.getFactorImportance(),
    repository.getPutWindow(),
    repository.getStudyResults(),
  ]);
  return c.json({ meta, data: { marketDeviation, factorImportance, putWindow, ...study } });
});

// 未知的 /api 網址回 JSON，不要落到 Astro 的 404 頁
api.all('*', (c) => c.json({ error: 'not_found' }, 404));
