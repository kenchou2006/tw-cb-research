import { Hono } from 'hono';
import { compareSeries, parseRange, sliceRange } from './lib/compare';
import { credibility, inactionCost, putPressure, type PutPressure } from './lib/checks';
import { isIsoDate } from './lib/dates';
import { applyListQuery, parseListQuery } from './lib/list-query';
import { callTriggerStreak, untradedRatio } from './lib/metrics';
import { describeBond } from './lib/narrative';
import { databaseRepository, type Repository } from './lib/repository';
import type { BondEvent, BondSummary, CallTerm, ConversionPriceChange, Explanation, FinancialReport, MarketDeviation, PutWindowPoint, StudyResults } from './lib/types';

/** `GET /market` 的內容：首頁、列表與日期表用的整個市場 */
export interface Market {
  /** 包含已下櫃的債券 */
  bonds: BondSummary[];
  /** 資料日期以後的事件 */
  events: BondEvent[];
}

/** `GET /bonds/:code` 的內容，個別債券的頁面都用這一份 */
export interface BondDetail extends BondSummary {
  conversionPrices: ConversionPriceChange[];
  callTerms: CallTerm[];
  /** 目前適用的股價贖回條件；streak 是股價連續達標的天數，不知道目前的轉換價時為 null */
  callTrigger: { streak: number | null } | null;
  explanation: Explanation | null;
  financials: FinancialReport[];
  putPressure: PutPressure | null;
  /** 資料日期以後的事件 */
  events: BondEvent[];
}

/** `GET /research` 的內容 */
export interface ResearchData extends StudyResults {
  marketDeviation: MarketDeviation[];
  factorImportance: { feature: string; meanAbsoluteShap: number }[];
  putWindow: PutWindowPoint[];
}

/** repository 由外層指定（示範版）；沒有指定時讀資料庫 */
export const api = new Hono<{ Variables: { repository: Repository } }>();

// 資料一天更新一次，換頁時不必重讀；出錯的回應不保留
api.use(async (c, next) => {
  await next();
  c.header('Cache-Control', c.res.ok ? 'public, max-age=300' : 'no-store');
});

api.get('/health', (c) => c.json({ ok: true }));

// 還沒接資料庫時明說，不拿示範資料代替
api.use(async (c, next) => {
  if (!c.get('repository')) {
    const repository = databaseRepository();
    if (!repository) return c.json({ error: 'no_database' }, 503);
    c.set('repository', repository);
  }
  return next();
});

api.get('/meta', async (c) => c.json(await c.get('repository').getMeta()));

api.get('/market', async (c) => {
  const repository = c.get('repository');
  const meta = await repository.getMeta();
  const [bonds, events] = await Promise.all([repository.listBonds(), repository.listEvents({ from: meta.dataDate })]);
  return c.json({ meta, data: { bonds, events } satisfies Market });
});

api.get('/bonds', async (c) => {
  const repository = c.get('repository');
  const { query, errors } = parseListQuery(new URL(c.req.url).searchParams);
  if (errors.length > 0) return c.json({ error: 'invalid_query', details: errors }, 400);
  const [meta, all] = await Promise.all([repository.getMeta(), repository.listBonds()]);
  return c.json({ meta, data: applyListQuery(all, query, meta.dataDate) });
});

api.get('/bonds/:code', async (c) => {
  const repository = c.get('repository');
  const code = c.req.param('code');
  const summary = await repository.getBond(code);
  if (!summary) return c.json({ error: 'bond_not_found' }, 404);
  const meta = await repository.getMeta();
  const [history, conversionPrices, callTerms, explanation, financials, events, all] = await Promise.all([
    repository.getHistory(code),
    repository.getConversionPrices(code),
    repository.getCallTerms(code),
    repository.getExplanation(code),
    repository.getFinancials(summary.bond.stockId),
    repository.listEvents({ code, from: meta.dataDate }),
    repository.listBonds(),
  ]);
  const { date } = summary.latest;
  const trigger = callTerms.find(({ kind, startDate, endDate }) => kind === 'price_trigger' && startDate <= date && date <= endDate);
  const detail: BondDetail = {
    ...summary,
    conversionPrices,
    callTerms,
    callTrigger: trigger ? { streak: callTriggerStreak(history, trigger) } : null,
    explanation,
    financials,
    putPressure: putPressure(summary, all, financials, meta.dataDate),
    events,
  };
  const narrative = describeBond(summary, explanation);
  const quality = {
    tradingDays: history.filter((day) => day.volume !== null).length,
    untradedRatio: untradedRatio(history),
    untradedRatio60: untradedRatio(history, 60),
  };
  return c.json({ meta, data: { ...detail, quality, narrative } });
});

api.get('/bonds/:code/history', async (c) => {
  const repository = c.get('repository');
  const code = c.req.param('code');
  if (!(await repository.getBond(code))) return c.json({ error: 'bond_not_found' }, 404);
  const [meta, data] = await Promise.all([repository.getMeta(), repository.getHistory(code)]);
  return c.json({ meta, data });
});

api.get('/bonds/:code/scenarios', async (c) => {
  const repository = c.get('repository');
  const code = c.req.param('code');
  if (!(await repository.getBond(code))) return c.json({ error: 'bond_not_found' }, 404);
  const [meta, data] = await Promise.all([repository.getMeta(), repository.getScenarios(code)]);
  return c.json({ meta, data });
});

api.get('/bonds/:code/financials', async (c) => {
  const repository = c.get('repository');
  const summary = await repository.getBond(c.req.param('code'));
  if (!summary) return c.json({ error: 'bond_not_found' }, 404);
  const [meta, data] = await Promise.all([repository.getMeta(), repository.getFinancials(summary.bond.stockId)]);
  return c.json({ meta, data });
});

api.get('/bonds/:code/checks', async (c) => {
  const repository = c.get('repository');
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
  const repository = c.get('repository');
  const code = c.req.param('code');
  if (!(await repository.getBond(code))) return c.json({ error: 'bond_not_found' }, 404);
  const range = parseRange(c.req.query('range'));
  if (!range) return c.json({ error: 'invalid_query', details: ['range'] }, 400);
  const [meta, history] = await Promise.all([repository.getMeta(), repository.getHistory(code)]);
  return c.json({ meta, data: compareSeries(sliceRange(history, range)) });
});

api.get('/events', async (c) => {
  const repository = c.get('repository');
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
  const repository = c.get('repository');
  const [meta, marketDeviation, factorImportance, putWindow, study] = await Promise.all([
    repository.getMeta(),
    repository.getMarketDeviation(),
    repository.getFactorImportance(),
    repository.getPutWindow(),
    repository.getStudyResults(),
  ]);
  return c.json({ meta, data: { marketDeviation, factorImportance, putWindow, ...study } satisfies ResearchData });
});

// 資料庫出錯時不把細節（主機、帳號）回傳給使用者
api.onError((error, c) => {
  console.error(error);
  return c.json({ error: 'internal_error' }, 500);
});

// 未知的 /api 網址回 JSON，不要落到 Astro 的 404 頁
api.all('*', (c) => c.json({ error: 'not_found' }, 404));
