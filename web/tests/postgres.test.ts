// 把示範資料寫進真的 PostgreSQL，確認讀回來的結果與示範資料相同。
// 執行：TEST_DATABASE_URL=postgres://postgres@localhost/postgres npm test
import { readFileSync, readdirSync } from 'node:fs';
import { Client } from 'pg';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { api } from '../src/api';
import { demoRepository as demo } from '../src/lib/demo-repository';
import { createPostgresRepository } from '../src/lib/postgres-repository';
import type { Repository } from '../src/lib/repository';
import type { BondSummary } from '../src/lib/types';
import { env } from './cloudflare-workers';

const adminUrl = process.env.TEST_DATABASE_URL;
const migrations = new URL('../../db/migrations/', import.meta.url);

function urlFor(database: string, user?: string) {
  const url = new URL(adminUrl!);
  if (!['localhost', '127.0.0.1'].includes(url.hostname)) throw new Error('測試會建立與刪除資料庫，只能用本機的 PostgreSQL');
  url.pathname = `/${database}`;
  if (user) url.searchParams.set('options', `-c role=${user}`);
  return url.toString();
}

async function withClient(database: string, run: (client: Client) => Promise<void>) {
  const client = new Client({ connectionString: urlFor(database) });
  await client.connect();
  try {
    await run(client);
  } finally {
    await client.end();
  }
}

const createDatabase = (name: string, fill: (client: Client) => Promise<void>) => async () => {
  await withClient('postgres', async (client) => {
    await client.query(`drop database if exists ${name} with (force)`);
    await client.query(`create database ${name}`);
  });
  await withClient(name, async (client) => {
    for (const file of readdirSync(migrations).sort()) await client.query(readFileSync(new URL(file, migrations), 'utf8'));
    await client.query(`insert into core.data_source (source_id, name, publisher, license, attribution, public_display)
                        values ('open', '測試來源', '測試', '測試', '測試', true)`);
    await fill(client);
    // 剛寫入的資料還沒有統計值，PostgreSQL 會選到很慢的查詢方式；正式資料庫會自動更新
    await client.query('analyze');
  });
};
const dropDatabase = (name: string) => () =>
  withClient('postgres', async (client) => void (await client.query(`drop database if exists ${name} with (force)`)));

/** 欄位名稱與資料表相同的物件陣列 */
const insert = (client: Client, table: string, rows: object[], conflict = '') =>
  rows.length === 0
    ? undefined
    : client.query(
        `insert into core.${table} (${Object.keys(rows[0]!).join(', ')})
         select ${Object.keys(rows[0]!).join(', ')} from json_populate_recordset(null::core.${table}, $1) ${conflict}`,
        [JSON.stringify(rows)],
      );

async function fillWithDemo(client: Client) {
  const source_id = 'open';
  const summaries = await demo.listBonds();
  const { rows: runs } = await client.query(`
    insert into core.model_run (kind, model_version, git_commit, train_end_date, is_published)
    values ('valuation', 'v1', 'x', null, true), ('deviation', 'd1', 'x', '2026-06-30', true), ('study', 's1', 'x', null, true)
    returning kind, model_run_id::int`);
  const run = Object.fromEntries(runs.map((row) => [row.kind, row.model_run_id]));

  // 同一家公司可以有兩檔債券
  const shared = 'on conflict do nothing';
  for (const { bond } of summaries) {
    const [history, prices, terms, explanation, scenarios, events] = await Promise.all([
      demo.getHistory(bond.code),
      demo.getConversionPrices(bond.code),
      demo.getCallTerms(bond.code),
      demo.getExplanation(bond.code),
      demo.getScenarios(bond.code),
      demo.listEvents({ code: bond.code }),
    ]);
    const bond_code = bond.code;
    await insert(client, 'stock', [{ stock_id: bond.stockId, name: bond.stockName, market: 'TWSE', source_id }], shared);
    await insert(client, 'bond', [
      {
        bond_code,
        name: bond.name,
        stock_id: bond.stockId,
        issue_date: bond.issueDate,
        maturity_date: bond.maturityDate,
        conversion_start_date: bond.conversionStartDate,
        conversion_end_date: bond.conversionEndDate,
        delisted_date: bond.delistedDate,
        issue_amount: bond.issueAmount,
        denomination: 100000,
        coupon_rate: bond.couponRate,
        maturity_redemption_price: bond.maturityPrice,
        is_secured: bond.isSecured,
        guarantor: bond.guarantor,
        conversion_price_known_through: '2026-12-30',
        source_id,
      },
    ]);
    await insert(client, 'bond_balance', [
      { bond_code, as_of_date: '2026-12-30', outstanding_amount: bond.outstandingAmount, source_id },
    ]);
    await insert(
      client,
      'conversion_price',
      prices.map((change) => ({ bond_code, effective_date: change.effectiveDate, price: change.price, reason: change.reason, source_id })),
    );
    await insert(
      client,
      'call_term',
      terms.map((term) => ({
        bond_code,
        kind: term.kind,
        start_date: term.startDate,
        end_date: term.endDate,
        trigger_ratio: term.triggerRatio,
        trigger_days: term.triggerDays,
        redemption_price: term.redemptionPrice,
        source_id,
      })),
    );
    await insert(
      client,
      'put_schedule',
      events.filter((event) => event.type === 'put').map((event) => ({ bond_code, put_date: event.startDate, put_price: 101, source_id })),
    );
    await insert(
      client,
      'stock_daily_price',
      history.map((day) => ({ stock_id: bond.stockId, trade_date: day.date, close: day.stockClose, volume: 1, adjustment_factor: 1, source_id })),
      shared,
    );
    await insert(
      client,
      'bond_daily_price',
      history.map((day) => ({ bond_code, trade_date: day.date, close: day.close, volume: day.volume, source_id })),
    );
    await insert(
      client,
      'valuation',
      history.map((day) => ({
        model_run_id: run.valuation,
        kind: 'valuation',
        bond_code,
        trade_date: day.date,
        theoretical_price: day.theoreticalPrice,
        delta: day.delta,
        stock_price: day.stockClose,
        conversion_price: day.conversionPrice,
        volatility: day.volatility,
        credit_spread: day.creditSpread,
        risk_free_rate: 0.015,
      })),
    );
    await insert(
      client,
      'valuation_scenario',
      (scenarios?.points ?? []).map((point) => ({
        model_run_id: run.valuation,
        bond_code,
        trade_date: scenarios!.date,
        stock_change: point.stockChange,
        volatility_change: point.volatilityChange,
        credit_spread_change: point.creditSpreadChange,
        theoretical_price: point.theoreticalPrice,
      })),
    );
    if (explanation) {
      const key = { model_run_id: run.deviation, bond_code, trade_date: explanation.date };
      await insert(client, 'deviation_prediction', [
        { ...key, kind: 'deviation', base_value: explanation.baseValue, predicted_deviation: explanation.predictedDeviation },
      ]);
      await insert(
        client,
        'deviation_contribution',
        explanation.contributions.map((item) => ({ ...key, feature: item.feature, shap_value: item.shapValue })),
      );
    }
    for (const event of events) {
      await client.query(
        `insert into core.bond_event (bond_code, event_type, start_date, end_date, note, last_trading_date, last_conversion_date, redemption_price, source_id)
         values ($1, $2, $3, $4, $5, $6, $7, $8, 'open')`,
        [bond_code, event.type, event.startDate, event.endDate, event.note, event.call?.lastTradingDate, event.call?.lastConversionDate, event.call?.redemptionPrice],
      );
    }
    await insert(
      client,
      'company_financial',
      (await demo.getFinancials(bond.stockId)).map((report) => ({
        stock_id: bond.stockId,
        fiscal_year: report.year,
        fiscal_quarter: report.quarter,
        published_date: report.publishedDate,
        total_assets: 1e8,
        total_liabilities: report.debtRatio * 1e8,
        current_assets: report.currentAssets,
        current_liabilities: report.currentLiabilities,
        revenue: 1e8,
        operating_income: report.operatingMargin! * 1e8,
        net_income: report.netMargin! * 1e8,
        source_id,
      })),
      shared,
    );
  }

  const study = await demo.getStudyResults();
  const key = { model_run_id: run.study, kind: 'study' };
  await insert(
    client,
    'convergence_estimate',
    study.convergence.map((row) => ({
      ...key,
      horizon_days: row.horizon,
      sample_group: row.group,
      beta: row.beta,
      standard_error: row.standardError,
      low: row.low,
      high: row.high,
      observations: row.observations,
    })),
  );
  await insert(
    client,
    'regression_estimate',
    study.regressions.map((row) => ({ ...key, ...row, standard_error: 0.01 })),
  );
  await insert(
    client,
    'portfolio_return',
    study.portfolios.map((row) => ({
      ...key,
      horizon_days: row.horizon,
      quintile: row.quintile,
      gross_return: row.grossReturn,
      net_return: row.netReturn,
    })),
  );
  await insert(
    client,
    'model_comparison',
    study.models.map((row) => ({ ...key, model_name: row.name, out_of_sample_r2: row.outOfSampleR2, mean_absolute_error: row.meanAbsoluteError })),
  );
}

/** 數字容許極小的四捨五入差異（示範資料的轉換價值取到小數第二位） */
function expectClose(actual: unknown, expected: unknown, path = ''): void {
  if (typeof expected === 'number' && typeof actual === 'number') {
    if (Math.abs(actual - expected) > 0.0051) throw new Error(`${path}：${actual} 與 ${expected} 不同`);
  } else if (expected !== null && typeof expected === 'object') {
    expect(Object.keys(actual as object).sort(), path).toEqual(Object.keys(expected).sort());
    for (const [key, value] of Object.entries(expected)) expectClose((actual as Record<string, unknown>)[key], value, `${path}.${key}`);
  } else {
    expect(actual, path).toBe(expected);
  }
}

// view 依今天的日期找下一個賣回日，示範資料則固定在 2026-12-30；賣回日過了以後兩邊本來就不同
const today = new Date().toLocaleDateString('sv-SE', { timeZone: 'Asia/Taipei' });
const withoutPastPut = (summary: BondSummary | null, reference: BondSummary | null) =>
  summary && reference?.bond.nextPutDate && reference.bond.nextPutDate < today
    ? { ...summary, bond: { ...summary.bond, nextPutDate: null, nextPutPrice: null } }
    : summary;

describe.skipIf(!adminUrl)('PostgreSQL 與示範資料一致', () => {
  const name = 'web_test_demo';
  let database: Repository;
  beforeAll(async () => {
    await createDatabase(name, fillWithDemo)();
    database = createPostgresRepository(urlFor(name, 'web_reader'));
  }, 60_000);
  afterAll(dropDatabase(name));

  it('列表、行情日期與模型版本', async () => {
    const [actual, expected] = [await database.listBonds(), await demo.listBonds()];
    expectClose(
      actual.map((item, i) => withoutPastPut(item, expected[i]!)),
      expected.map((item) => withoutPastPut(item, item)),
    );
    expect(await database.getMeta()).toMatchObject({
      isDemo: false,
      hasBondQuotes: true,
      dataDate: '2026-12-30',
      models: [
        { kind: 'valuation', version: 'v1', trainEndDate: null },
        { kind: 'deviation', version: 'd1', trainEndDate: '2026-06-30' },
        { kind: 'study', version: 's1', trainEndDate: null },
      ],
    });
  });

  it('每檔債券的明細', async () => {
    for (const { bond } of await demo.listBonds()) {
      const { code, stockId } = bond;
      const reference = await demo.getBond(code);
      expectClose(withoutPastPut(await database.getBond(code), reference), withoutPastPut(reference, reference), code);
      expectClose(await database.getHistory(code), await demo.getHistory(code), code);
      expectClose(await database.getConversionPrices(code), await demo.getConversionPrices(code), code);
      expectClose(await database.getScenarios(code), await demo.getScenarios(code), code);
      expectClose(await database.getFinancials(stockId), await demo.getFinancials(stockId), code);
      const byKind = (terms: { kind: string }[]) => terms.toSorted((a, b) => a.kind.localeCompare(b.kind));
      expectClose(byKind(await database.getCallTerms(code)), byKind(await demo.getCallTerms(code)), code);
      const [actual, expected] = [await database.getExplanation(code), await demo.getExplanation(code)];
      const byFeature = (item: typeof actual) =>
        item && { ...item, contributions: item.contributions.toSorted((a, b) => a.feature.localeCompare(b.feature)) };
      expectClose(byFeature(actual), byFeature(expected), code);
    }
  });

  it('事件與研究結果', async () => {
    const range = { from: '2026-12-30', to: '2027-03-30' };
    const sorted = (events: { code: string; startDate: string; type: string }[]) =>
      events.toSorted((a, b) => `${a.startDate}${a.code}${a.type}`.localeCompare(`${b.startDate}${b.code}${b.type}`));
    expect(sorted(await database.listEvents(range))).toEqual(sorted(await demo.listEvents(range)));
    expectClose(await database.getMarketDeviation(), await demo.getMarketDeviation());
    expectClose(await database.getPutWindow(), await demo.getPutWindow());
    const byFeature = (items: { feature: string }[]) => items.toSorted((a, b) => a.feature.localeCompare(b.feature));
    expectClose(byFeature(await database.getFactorImportance()), byFeature(await demo.getFactorImportance()));
    // 資料庫依名稱排序，中文的順序可能和示範資料不同
    const byName = ({ regressions, ...rest }: Awaited<ReturnType<Repository['getStudyResults']>>) => ({
      ...rest,
      regressions: regressions.toSorted((a, b) => `${a.study}${a.variable}`.localeCompare(`${b.study}${b.variable}`)),
    });
    expectClose(byName(await database.getStudyResults()), byName(await demo.getStudyResults()));
  });

  it('贖回日未知的公告持續列出，到下櫃為止', async () => {
    await withClient(name, async (client) => {
      await client.query(`insert into core.bond_event (bond_code, event_type, start_date, last_conversion_date, source_id)
                          values ('DEMO01', 'call', '2026-12-20', '2027-01-10', 'open'), ('DEMO11', 'call', '2026-01-05', null, 'open')`);
    });
    const calls = (await database.listEvents({ from: '2026-12-30' })).filter((event) => event.type === 'call');
    expect(calls).toMatchObject([
      { code: 'DEMO01', endDate: null, call: { lastConversionDate: '2027-01-10', redemptionPrice: null } },
      { code: 'DEMO05' },
    ]);
  });

  it('同時發出的查詢都能完成，其中一個失敗不影響其他', async () => {
    const repository = createPostgresRepository(urlFor(name, 'web_reader'));
    const [bad, good] = await Promise.allSettled([repository.listEvents({ from: '不是日期' }), repository.listBonds()]);
    expect(bad.status).toBe('rejected');
    expect(good.status).toBe('fulfilled');
  });
});

describe.skipIf(!adminUrl)('只有發行資料與股價', () => {
  const name = 'web_test_open_data';
  const get = async (path: string) => {
    const response = await api.request(path);
    return { status: response.status, body: (await response.json()) as any };
  };
  beforeAll(
    createDatabase(name, async (client) => {
      await client.query(`
        insert into core.stock (stock_id, name, market, source_id) values ('9001', '測試', 'TWSE', 'open'), ('9002', '新債', 'TPEX', 'open');
        insert into core.bond (bond_code, name, stock_id, issue_date, maturity_date, issue_amount, is_secured, conversion_price_known_through, source_id)
          values ('90011', '測試一', '9001', '2026-06-01', '2029-06-01', 1e9, false, '2026-06-01', 'open'),
                 ('90021', '新債一', '9002', '2026-12-31', '2029-12-31', 1e9, false, '2026-12-31', 'open');
        insert into core.conversion_price (bond_code, effective_date, price, reason, source_id)
          values ('90011', '2026-06-01', 50, 'issue', 'open'), ('90021', '2026-12-31', 20, 'issue', 'open');
        insert into core.stock_daily_price (stock_id, trade_date, close, volume, source_id)
          values ('9001', '2026-12-29', 41, 1, 'open'), ('9001', '2026-12-30', 40, 1, 'open'), ('9002', '2026-12-30', 21, 1, 'open');`);
    }),
    60_000,
  );
  beforeAll(() => {
    env.HYPERDRIVE = { connectionString: urlFor(name, 'web_reader') };
  });
  afterAll(async () => {
    delete env.HYPERDRIVE;
    await dropDatabase(name)();
  });

  it('不知道的數字是 null，不用發行時轉換價代替', async () => {
    const { body } = await get('/bonds/90011');
    expect(body.meta).toMatchObject({ isDemo: false, hasBondQuotes: false, dataDate: '2026-12-30', today });
    expect(body.data.bond).toMatchObject({ issueConversionPrice: 50, maturityPrice: null, outstandingAmount: null });
    expect(body.data.latest).toMatchObject({ stockClose: 40, volume: null, close: null, conversionPrice: null, conversionValue: null, theoreticalPrice: null });
    expect(body.data.quality).toEqual({ tradingDays: 0, untradedRatio: null, untradedRatio60: null });
    expect(body.data.narrative.sentences.join('')).toContain('40.00 元，是發行時轉換價 50.00 元的 80%');
  });

  it('剛發行、還沒有股價的債券也能顯示', async () => {
    const { body } = await get('/bonds/90021');
    expect(body.data.latest).toMatchObject({ date: '2026-12-30', stockClose: null });
  });

  it.each(['/bonds?sort=issueParity', '/bonds/90011/history', '/bonds/90011/compare', '/bonds/90011/scenarios', '/bonds/90011/checks', '/research', '/events'])(
    '%s 沒有資料時仍正常回應',
    async (path) => {
      expect((await get(path)).status).toBe(200);
    },
  );

  it('資料庫連不上時回報錯誤，不改用示範資料，也不洩漏連線細節', async () => {
    const saved = env.HYPERDRIVE;
    env.HYPERDRIVE = { connectionString: 'postgres://nobody:secret@127.0.0.1:1/none' };
    expect(await get('/bonds')).toEqual({ status: 500, body: { error: 'internal_error' } });
    env.HYPERDRIVE = saved!;
  });
});
