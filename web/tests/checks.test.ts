import { describe, expect, it } from 'vitest';
import { credibility, inactionCost, putPressure } from '../src/lib/checks';
import { demoRepository as repository } from '../src/lib/demo-repository';
import type { Bond, BondSummary, FinancialReport, ScenarioGrid } from '../src/lib/types';

const TODAY = '2026-12-30';
const base = (await repository.getBond('DEMO01'))!;
const withBond = (changes: Partial<Bond>): BondSummary => ({ ...base, bond: { ...base.bond, ...changes } });
const report = (currentAssets: number | null, currentLiabilities: number | null) =>
  [{ year: 2026, quarter: 3, publishedDate: '2026-11-13', currentAssets, currentLiabilities }] as FinancialReport[];

describe('賣回兌現壓力', () => {
  const first = withBond({ code: 'A', nextPutDate: '2027-01-15', nextPutPrice: 101, outstandingAmount: 1000 });
  const second = withBond({ code: 'B', nextPutDate: '2027-07-10', nextPutPrice: 102, outstandingAmount: 500 });
  const others = [
    withBond({ code: 'C', nextPutDate: '2027-12-30' }),
    withBond({ code: 'F', nextPutDate: '2026-12-29' }),
    withBond({ code: 'D', nextPutDate: '2027-02-01', stockId: '別家' }),
    withBond({ code: 'E', nextPutDate: '2027-02-01', delistedDate: '2026-01-01' }),
  ];

  it('只合計同公司、未來 12 個月內、未下櫃的債券', () => {
    const result = putPressure(second, [second, first, ...others], report(4000, 1000), TODAY)!;
    expect(result.bonds.map(({ code }) => code)).toEqual(['A', 'B']);
    expect(result.total).toBe(1520);
    expect(result.workingCapital).toBe(3000);
    expect(result.shareOfCurrentAssets).toBeCloseTo(0.38);
    expect(result.shareOfWorkingCapital).toBeCloseTo(1520 / 3000);
  });

  it('缺少任何一檔的賣回價時不給合計', () => {
    const result = putPressure(first, [first, { ...second, bond: { ...second.bond, nextPutPrice: null } }], report(4000, 1000), TODAY)!;
    expect(result).toMatchObject({ total: null, shareOfCurrentAssets: null, shareOfWorkingCapital: null });
    expect(result.bonds[0]!.amount).toBe(1010);
  });

  it('營運資金不是正值或沒有財報時不算比例', () => {
    expect(putPressure(first, [first], report(900, 1000), TODAY)).toMatchObject({ workingCapital: -100, shareOfWorkingCapital: null });
    expect(putPressure(first, [first], report(null, null), TODAY)).toMatchObject({ total: 1010, shareOfCurrentAssets: null, workingCapital: null });
    expect(putPressure(first, [first], [], TODAY)).toMatchObject({ total: 1010, report: null, currentAssets: null });
  });

  it('範圍含評價日當天到滿 12 個月的前一天，不受這檔債券自己的賣回日影響', () => {
    const edge = (code: string, nextPutDate: string) => withBond({ code, nextPutDate, nextPutPrice: 100, outstandingAmount: 1 });
    const far = edge('X', '2028-06-01');
    const result = putPressure(far, [far, edge('Y', '2026-12-30'), edge('Z', '2027-12-29')], [], TODAY)!;
    expect(result).toMatchObject({ from: '2026-12-30', to: '2027-12-30', total: 2 });
    expect(putPressure(far, [far], [], TODAY)).toMatchObject({ bonds: [], total: 0 });
  });

  it('已下櫃時不適用', () => {
    expect(putPressure(withBond({ delistedDate: '2026-01-01' }), [], [], TODAY)).toBeNull();
  });
});

describe('錯價可信度', () => {
  const point = (stockChange: number, volatilityChange: number, theoreticalPrice: number) => ({
    stockChange,
    volatilityChange,
    creditSpreadChange: 0,
    theoreticalPrice,
  });
  // 股價變動的情境不是模型假設，不能影響範圍
  const grid: ScenarioGrid = {
    date: TODAY,
    points: [point(-0.2, 0, 50), point(0, -0.05, 100), point(0, 0, 102), point(0, 0.05, 105), point(0.2, 0, 200)],
  };
  const on = (close: number | null, volume: number | null = close === null ? 0 : 1) => [{ ...base.latest, date: TODAY, close, volume }];

  it.each([
    [99, 'below'],
    [106, 'above'],
    [103, 'mixed'],
    [100, 'mixed'],
  ])('市價 %d 的方向是 %s', (close, direction) => {
    expect(credibility(on(close), grid)).toMatchObject({ low: 100, high: 105, count: 3, traded: true, direction });
  });

  it('無成交與沒有行情時不判斷方向', () => {
    expect(credibility(on(null), grid)).toMatchObject({ traded: false, direction: null });
    expect(credibility(on(null, null), grid)).toMatchObject({ traded: null, direction: null });
    expect(credibility([], grid)).toMatchObject({ traded: null, direction: null });
  });

  it('沒有足夠情境時為 null', () => {
    expect(credibility(on(99), null)).toBeNull();
    expect(credibility(on(99), { date: TODAY, points: [point(0, 0, 102)] })).toBeNull();
  });
});

describe('不行動的代價', async () => {
  const load = async (code: string) => ({
    summary: (await repository.getBond(code))!,
    history: await repository.getHistory(code),
    terms: await repository.getCallTerms(code),
    events: await repository.listEvents({ code, from: TODAY }),
  });
  const called = await load('DEMO05');

  it('有公告時以公告的期限與贖回價計算', () => {
    const { summary, history, terms, events } = called;
    const result = inactionCost(summary, history, terms, events, TODAY)!;
    expect(result.notice).toMatchObject({ lastTradingDate: '2027-01-20', lastConversionDate: '2027-01-28' });
    expect(result.lastConversionDate).toBe('2027-01-28');
    expect(result.lossPerBond).toBeCloseTo((summary.latest.conversionValue! - 100) * 1000);
    // 每張 10 萬元面額可換的股數 × 股價 − 贖回金額
    expect(result.lossPerBond! / ((100000 / 61) * 88 - 100000)).toBeCloseTo(1, 3);
  });

  it('公告沒有贖回價時不用條款代替，贖回日過了就不再算公告', () => {
    const { summary, history, terms, events } = called;
    const unknown = events.map((event) => ({ ...event, call: event.call && { ...event.call, redemptionPrice: null, lastConversionDate: null } }));
    expect(inactionCost(summary, history, terms, unknown, TODAY)).toMatchObject({ redemptionPrice: null, lossPerBond: null, lastConversionDate: null });
    expect(inactionCost(summary, history, terms, events, '2027-01-30')!.notice).toBeNull();
    expect(inactionCost(summary, history, terms, events, '2026-12-28')!.notice).toBeNull();
  });

  it('不知道目前的轉換價或條款時都是 null', () => {
    const { summary } = called;
    const latest = { ...summary.latest, conversionPrice: null, conversionValue: null };
    const result = inactionCost({ ...summary, latest }, [latest], called.terms, [], TODAY)!;
    expect(result).toMatchObject({ trigger: { days: null, required: 30 }, conversionValue: null, lossPerBond: null });
    expect(inactionCost(summary, called.history, [], [], TODAY)).toMatchObject({ trigger: null, redemptionPrice: null, lossPerBond: null });
  });

  it('不能轉換時不給金額', () => {
    const { summary, history, terms, events } = called;
    const at = (today: string, bond: Partial<Bond> = {}, list = events) =>
      inactionCost({ ...summary, bond: { ...summary.bond, ...bond } }, history, terms, list, today)!;
    expect(at('2027-01-28')).toMatchObject({ conversion: 'open', lossPerBond: expect.any(Number) });
    expect(at('2027-01-29')).toMatchObject({ conversion: 'ended', lossPerBond: null });
    expect(at(TODAY, { conversionEndDate: '2026-12-29' }, [])).toMatchObject({ conversion: 'ended', lossPerBond: null });
    expect(at(TODAY, { conversionStartDate: '2026-12-31' }, [])).toMatchObject({ conversion: 'not_started', lossPerBond: null });
  });

  it('已下櫃時不適用', async () => {
    const { summary, history, terms, events } = await load('DEMO11');
    expect(inactionCost(summary, history, terms, events, TODAY)).toBeNull();
  });
});

it('示範資料中同一家公司的兩檔債券使用相同股價', async () => {
  const stock = new Map((await repository.getHistory('DEMO01')).map((day) => [day.date, day.stockClose]));
  for (const day of await repository.getHistory('DEMO12')) expect(day.stockClose).toBe(stock.get(day.date));
});
