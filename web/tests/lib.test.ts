import { describe, expect, it } from 'vitest';
import { niceTicks } from '../src/lib/chart-scale';
import { compareSeries } from '../src/lib/compare';
import { isIsoDate } from '../src/lib/dates';
import { applyListQuery, parseListQuery } from '../src/lib/list-query';
import {
  callTriggerStreak,
  conversionPremium,
  conversionValue,
  deviationChange,
  holdingReturn,
  priceDeviation,
  untradedRatio,
} from '../src/lib/metrics';
import { describeBond } from '../src/lib/narrative';
import { demoRepository as repository } from '../src/lib/demo-repository';
import type { DailyMetric } from '../src/lib/types';

const day = (date: string, close: number | null, stock: number): DailyMetric => ({
  date,
  close,
  volume: close === null ? 0 : 1,
  stockClose: stock,
  stockAdjustedClose: stock,
  conversionPrice: 100,
  conversionValue: stock,
  premium: null,
  theoreticalPrice: null,
  delta: null,
  volatility: null,
  creditSpread: null,
  deviation: null,
});

describe('指標', () => {
  it('依定義計算', () => {
    expect(conversionValue(60, 50)).toBe(120);
    expect(conversionPremium(126, 120)).toBeCloseTo(0.05);
    expect(priceDeviation(114, 120)).toBeCloseTo(-0.05);
  });

  it('沒有成交就沒有溢價率與偏誤', () => {
    expect(conversionPremium(null, 120)).toBeNull();
    expect(priceDeviation(null, 120)).toBeNull();
  });
});

describe('報酬與條款', () => {
  it('持有到賣回的報酬，不足一年不年化', () => {
    const put = { date: '2028-01-01', price: 121 };
    const long = holdingReturn(100, put, '2026-01-01', 0)!;
    expect(long.total).toBeCloseTo(0.21);
    expect(long.annualized).toBeCloseTo(0.1, 3);
    expect(holdingReturn(110, put, '2027-12-01', 0)).toEqual({ total: expect.closeTo(0.1), annualized: null });
    expect(holdingReturn(null, put, '2026-01-01', 0)).toBeNull();
    expect(holdingReturn(100, put, '2028-01-02', 0)).toBeNull();
    expect(holdingReturn(100, put, '2026-01-01', 0.01)).toBeNull();
  });

  it('贖回門檻只計算最近連續達標的天數', () => {
    const term = {
      kind: 'price_trigger' as const,
      startDate: '2026-01-02',
      endDate: '2026-12-31',
      triggerRatio: 1.3,
      triggerDays: 30,
      redemptionPrice: 100,
    };
    const run = (...stocks: number[]) => stocks.map((stock, i) => day(`2026-01-0${i + 1}`, null, stock));
    expect(callTriggerStreak(run(140, 129, 130, 131), term)).toBe(2);
    expect(callTriggerStreak(run(140, 140, 129), term)).toBe(0);
    // 適用期間開始前的日子不算
    expect(callTriggerStreak(run(140, 140, 140), term)).toBe(2);
  });

  it('偏誤變化略過無成交日', () => {
    const at = (date: string, deviation: number | null) => ({ ...day(date, null, 1), deviation });
    const history = [at('a', -0.05), at('b', null), at('c', -0.03), at('d', -0.01), at('e', null)];
    expect(deviationChange(history, 2)).toEqual({ from: -0.05, to: -0.01, fromDate: 'a', toDate: 'd' });
    expect(deviationChange(history, 4)).toBeNull();
  });
});

describe('股債對比', () => {
  it('跳過無成交日，股票取相同日期', () => {
    const { points, stats } = compareSeries([
      day('2026-01-01', null, 50),
      day('2026-01-02', 100, 100),
      day('2026-01-05', null, 150),
      day('2026-01-06', 110, 120),
      day('2026-01-07', 99, 90),
    ]);
    expect(points[0]).toEqual({ date: '2026-01-02', bond: 100, stock: 100 });
    expect(points[1]!.bond).toBeNull();
    expect(stats!.stock.totalReturn).toBeCloseTo(-0.1);
    expect(stats!.bond.maxDrawdown).toBeCloseTo(-0.1);
    expect(stats!.stock.maxDrawdown).toBeCloseTo(-0.25);
    // 只有兩段報酬，不足以估計參與程度
    expect(stats!.participation).toBeNull();
    // 三個交易日間隔，兩段報酬
    const expected = Math.sqrt(((Math.log(1.1) ** 2 + Math.log(0.9) ** 2) / 3) * 252);
    expect(stats!.bond.annualizedVolatility).toBeCloseTo(expected);
    expect(stats!.bond.downsideDeviation).toBeCloseTo(Math.sqrt((Math.log(0.9) ** 2 / 3) * 252));
    expect(stats).toMatchObject({ tradedDays: 3, totalDays: 4 });
  });

  it('漲跌參與程度能還原已知的迴歸係數', () => {
    const history = [day('2026-01-01', 100, 100)];
    for (let i = 0; i < 40; i++) {
      const stockReturn = 0.01 * (((i * 7) % 11) - 5);
      const bondReturn = 0.001 + 0.8 * Math.max(stockReturn, 0) + 0.3 * Math.min(stockReturn, 0);
      const previous = history.at(-1)!;
      history.push(day(`d${i}`, previous.close! * (1 + bondReturn), previous.stockClose! * (1 + stockReturn)));
    }
    const { participation } = compareSeries(history).stats!;
    expect(participation!.up).toBeCloseTo(0.8);
    expect(participation!.down).toBeCloseTo(0.3);
  });

  it('成交日不足兩天時不計算', () => {
    expect(compareSeries([day('2026-01-02', 100, 100), day('2026-01-05', null, 90)]).stats).toBeNull();
    expect(compareSeries([]).stats).toBeNull();
  });
});

describe('列表查詢', async () => {
  const all = await repository.listBonds();
  const { dataDate } = await repository.getMeta();
  const run = (search: string) => applyListQuery(all, parseListQuery(new URLSearchParams(search)).query, dataDate);

  it('回報不合法的參數並使用預設值', () => {
    const { query, errors } = parseListQuery(new URLSearchParams('tab=x&priceMax=abc&sort=code&dir='));
    expect(errors).toEqual(['tab', 'priceMax']);
    expect(query).toMatchObject({ tab: 'all', priceMax: null, dir: 'asc' });
  });

  it('百分比上限以 % 為單位，並排除沒有數值的債券', () => {
    const rows = run('premiumMax=5');
    expect(rows.length).toBeGreaterThan(0);
    expect(rows.every(({ latest }) => latest.premium !== null && latest.premium <= 0.05)).toBe(true);
  });

  it('沒有值的債券不論方向都排最後', () => {
    for (const dir of ['asc', 'desc']) {
      const puts = run(`sort=put&dir=${dir}`).map(({ bond }) => bond.nextPutDate);
      const firstNull = puts.indexOf(null);
      expect(firstNull).toBeGreaterThan(0);
      expect(puts.slice(firstNull).every((value) => value === null)).toBe(true);
    }
  });

  it('已下櫃的債券只出現在自己的頁籤', () => {
    expect(run('tab=delisted').map(({ bond }) => bond.code)).toEqual(['DEMO11']);
    expect(run('').some(({ bond }) => bond.delistedDate !== null)).toBe(false);
  });

  it('情境頁籤與搜尋', () => {
    expect(run('tab=new').map(({ bond }) => bond.code)).toEqual(['DEMO03', 'DEMO07']);
    expect(run('q=demo05')).toHaveLength(1);
    expect(run('tab=below-model').every(({ latest }) => latest.deviation! < 0)).toBe(true);
  });
});

describe('示範資料', async () => {
  const all = await repository.listBonds();

  it('符合資料表的規則', async () => {
    for (const { bond } of all) {
      const history = await repository.getHistory(bond.code);
      if (bond.delistedDate) expect(history.at(-1)!.date < bond.delistedDate).toBe(true);
      for (const metric of await repository.getHistory(bond.code)) {
        expect(metric.volume === 0).toBe(metric.close === null);
        expect(metric.date >= bond.issueDate).toBe(true);
      }
      const { baseValue, contributions, predictedDeviation } = (await repository.getExplanation(bond.code))!;
      const sum = contributions.reduce((total, item) => total + item.shapValue, baseValue);
      expect(sum).toBeCloseTo(predictedDeviation, 6);
    }
  });

  it('轉換價在生效日當天才改變', async () => {
    const history = await repository.getHistory('DEMO01');
    expect(history.find(({ date }) => date === '2026-08-04')!.conversionPrice).toBe(58);
    expect(history.find(({ date }) => date === '2026-08-05')!.conversionPrice).toBe(55.4);
  });

  it('跨期事件與查詢區間重疊時會列出', async () => {
    const events = await repository.listEvents({ from: '2027-01-25', to: '2027-01-26' });
    expect(events).toMatchObject([
      { code: 'DEMO05', type: 'call' },
      { code: 'DEMO08', type: 'conversion_suspension' },
    ]);
  });
});

it('刻度涵蓋資料範圍', () => {
  expect(niceTicks(93, 141)).toEqual([90, 100, 110, 120, 130, 140, 150]);
  expect(niceTicks(100, 100).length).toBeGreaterThan(1);
});

it('日期檢查會拒絕不存在的日期', () => {
  expect(isIsoDate('2026-02-28')).toBe(true);
  expect(isIsoDate('2026-02-30')).toBe(false);
  expect(isIsoDate('2026-13-01')).toBe(false);
});

it('白話說明不替無成交的債券寫出市價或偏誤', async () => {
  const untraded = (await repository.getBond('DEMO06'))!;
  expect(untraded.latest.close).toBeNull();
  const text = describeBond(untraded, null).sentences.join('');
  expect(text).toContain('沒有成交');
  expect(text).not.toContain('理論價');
});

it('無成交比例只看指定的最近天數', () => {
  const history = [day('a', null, 1), day('b', null, 1), day('c', 1, 1), day('d', null, 1)];
  expect(untradedRatio(history)).toBe(0.75);
  expect(untradedRatio(history, 2)).toBe(0.5);
  expect(untradedRatio(history, 60)).toBe(0.75);
  expect(untradedRatio([])).toBeNull();
});

it('情境的基準點等於目前理論價，且涵蓋所有組合', async () => {
  for (const { bond, latest } of await repository.listBonds()) {
    const grid = await repository.getScenarios(bond.code);
    if (bond.delistedDate) {
      expect(grid).toBeNull();
      continue;
    }
    expect(grid!.points).toHaveLength(5 * 3 * 3);
    const base = grid!.points.find((p) => !p.stockChange && !p.volatilityChange && !p.creditSpreadChange)!;
    expect(base.theoreticalPrice).toBe(latest.theoreticalPrice);
  }
});

it('賣回日前後只納入已過賣回日的債券', async () => {
  const window = await repository.getPutWindow();
  expect(window[0]!.offset).toBeGreaterThanOrEqual(-60);
  expect(window.at(-1)!.offset).toBeLessThanOrEqual(60);
  // DEMO02、10 的賣回日落在資料期間內
  expect(Math.max(...window.map((point) => point.count))).toBe(2);
  expect(window.every((point) => point.averageAbsoluteDeviation >= Math.abs(point.averageDeviation) - 1e-12)).toBe(true);
});

it('沒有未來賣回日的債券，偏誤原因不會出現距離賣回日', async () => {
  for (const { bond } of await repository.listBonds()) {
    const features = (await repository.getExplanation(bond.code))!.contributions.map((item) => item.feature);
    expect(features.includes('距離賣回日')).toBe(bond.nextPutDate !== null);
  }
});
