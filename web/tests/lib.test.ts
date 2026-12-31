import { describe, expect, it } from 'vitest';
import { niceTicks } from '../src/lib/chart-scale';
import { compareSeries } from '../src/lib/compare';
import { isIsoDate } from '../src/lib/dates';
import { applyListQuery, parseListQuery } from '../src/lib/list-query';
import { conversionPremium, conversionValue, priceDeviation } from '../src/lib/metrics';
import { repository } from '../src/lib/repository';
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
    expect(stats!.upParticipation).toBeCloseTo(0.5);
    expect(stats!.downParticipation).toBeCloseTo(0.4);
    // 三個交易日間隔，兩段報酬
    const expected = Math.sqrt(((Math.log(1.1) ** 2 + Math.log(0.9) ** 2) / 3) * 252);
    expect(stats!.bond.annualizedVolatility).toBeCloseTo(expected);
    expect(stats).toMatchObject({ tradedDays: 3, totalDays: 4 });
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
    expect(events).toMatchObject([{ code: 'DEMO08', type: 'conversion_suspension' }]);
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
