import { Hono } from 'hono';
import { compareSeries, parseRange, sliceRange } from './lib/compare';
import { credibility, inactionCost, putPressure } from './lib/checks';
import { isIsoDate } from './lib/dates';
import { applyListQuery, parseListQuery } from './lib/list-query';
import { untradedRatio } from './lib/metrics';
import { describeBond } from './lib/narrative';
import { repositoryFor } from './lib/repository';

export const api = new Hono();

api.get('/health', (c) => c.json({ ok: true }));

api.get('/meta', async (c) => c.json(await repositoryFor(c.req.raw).getMeta()));

api.get('/bonds', async (c) => {
  const repository = repositoryFor(c.req.raw);
  const { query, errors } = parseListQuery(new URL(c.req.url).searchParams);
  if (errors.length > 0) return c.json({ error: 'invalid_query', details: errors }, 400);
  const [meta, all] = await Promise.all([repository.getMeta(), repository.listBonds()]);
  return c.json({ meta, data: applyListQuery(all, query, meta.dataDate) });
});

api.get('/bonds/:code', async (c) => {
  const repository = repositoryFor(c.req.raw);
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
    tradingDays: history.filter((day) => day.volume !== null).length,
    untradedRatio: untradedRatio(history),
    untradedRatio60: untradedRatio(history, 60),
  };
  return c.json({ meta, data: { ...summary, quality, conversionPrices, callTerms, explanation, narrative } });
});

api.get('/bonds/:code/history', async (c) => {
  const repository = repositoryFor(c.req.raw);
  const code = c.req.param('code');
  if (!(await repository.getBond(code))) return c.json({ error: 'bond_not_found' }, 404);
  const [meta, data] = await Promise.all([repository.getMeta(), repository.getHistory(code)]);
  return c.json({ meta, data });
});

api.get('/bonds/:code/scenarios', async (c) => {
  const repository = repositoryFor(c.req.raw);
  const code = c.req.param('code');
  if (!(await repository.getBond(code))) return c.json({ error: 'bond_not_found' }, 404);
  const [meta, data] = await Promise.all([repository.getMeta(), repository.getScenarios(code)]);
  return c.json({ meta, data });
});

api.get('/bonds/:code/financials', async (c) => {
  const repository = repositoryFor(c.req.raw);
  const summary = await repository.getBond(c.req.param('code'));
  if (!summary) return c.json({ error: 'bond_not_found' }, 404);
  const [meta, data] = await Promise.all([repository.getMeta(), repository.getFinancials(summary.bond.stockId)]);
  return c.json({ meta, data });
});

api.get('/bonds/:code/checks', async (c) => {
  const repository = repositoryFor(c.req.raw);
  const code = c.req.param('code');
  const summary = await repository.getBond(code);
  if (!summary) return c.json({ error: 'bond_not_found' }, 404);
  const meta = await repository.getMeta();
  const [all, history, callTerms, scenarios, financials, events] = await Promise.all([
    repository.listBonds(),
    repository.getHistory(code),
    repository.getCallTerms(code),
    repository.getScenarios(code),
    repository.getFinancials(summary.bond.stockId),
    repository.listEvents({ code, from: meta.dataDate }),
  ]);
  return c.json({
    meta,
    data: {
      putPressure: putPressure(summary, all, financials, meta.dataDate),
      credibility: credibility(history, scenarios),
      inactionCost: inactionCost(summary, history, callTerms, events, meta.dataDate),
    },
  });
});

api.get('/bonds/:code/compare', async (c) => {
  const repository = repositoryFor(c.req.raw);
  const code = c.req.param('code');
  if (!(await repository.getBond(code))) return c.json({ error: 'bond_not_found' }, 404);
  const range = parseRange(c.req.query('range'));
  if (!range) return c.json({ error: 'invalid_query', details: ['range'] }, 400);
  const [meta, history] = await Promise.all([repository.getMeta(), repository.getHistory(code)]);
  return c.json({ meta, data: compareSeries(sliceRange(history, range)) });
});

api.get('/events', async (c) => {
  const repository = repositoryFor(c.req.raw);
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
  const repository = repositoryFor(c.req.raw);
  const [meta, marketDeviation, factorImportance, putWindow, study] = await Promise.all([
    repository.getMeta(),
    repository.getMarketDeviation(),
    repository.getFactorImportance(),
    repository.getPutWindow(),
    repository.getStudyResults(),
  ]);
  return c.json({ meta, data: { marketDeviation, factorImportance, putWindow, ...study } });
});

// 資料庫出錯時不把細節（主機、帳號）回傳給使用者
api.onError((error, c) => {
  console.error(error);
  return c.json({ error: 'internal_error' }, 500);
});

// 未知的 /api 網址回 JSON，不要落到 Astro 的 404 頁
api.all('*', (c) => c.json({ error: 'not_found' }, 404));
