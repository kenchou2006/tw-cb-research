import { describe, expect, it } from 'vitest';
import { choicesOf } from '../src/lib/choices';
import { demoRepository as repository } from '../src/lib/demo-repository';
import { parseView, VIEWS } from '../src/lib/list-query';
import { dayText, parseCost, paybackOf, spanText } from '../src/lib/payback';
import { routeOf } from '../src/lib/route';
import { soonBonds, windowTicks } from '../src/lib/soon';

const TODAY = '2026-12-30';
const all = await repository.listBonds();
const events = await repository.listEvents({ from: TODAY });
const bond = (code: string) => all.find((item) => item.bond.code === code)!;
const choices = (code: string, today = TODAY) => choicesOf(bond(code), events, today);
const pick = (code: string, key: string, today = TODAY) => choices(code, today).find((choice) => choice.key === key)!;

describe('手上有一張，可以怎麼做', () => {
  it('賣回前：賣回、轉換、賣掉、什麼都不做', () => {
    expect(choices('DEMO01').map(({ key }) => key)).toEqual(['put', 'convert', 'sell', 'hold']);
    expect(pick('DEMO01', 'put')).toMatchObject({ amount: 101_000, open: true });
    expect(pick('DEMO09', 'put').when).toBe('2027 年 11 月 5 日才能賣回，要提前申請');
    expect(pick('DEMO01', 'hold').when).toContain('2028 年 1 月 15 日到期');
    expect(pick('DEMO01', 'hold').note).toContain('不會自動還錢');
  });

  it('公告贖回後沒有賣回，什麼都不做會少拿', () => {
    expect(choices('DEMO05').map(({ key }) => key)).toEqual(['convert', 'sell', 'hold']);
    expect(pick('DEMO05', 'convert')).toMatchObject({ amount: 144_260, when: '最晚 1 月 28 日申請' });
    expect(pick('DEMO05', 'hold')).toMatchObject({ amount: 100_000, when: '1 月 29 日被公司贖回', note: '比現在換成股票少 44,260 元。' });
  });

  it('不能做的事會標出來', () => {
    expect(pick('DEMO04', 'convert')).toMatchObject({ open: true });
    expect(pick('DEMO04', 'convert').note).toContain('1 月 8 日到 1 月 14 日不能申請');
    expect(pick('DEMO04', 'convert', '2027-01-10')).toMatchObject({ open: false, when: '停止轉換中，到 1 月 14 日' });
    expect(pick('DEMO07', 'convert')).toMatchObject({ open: false });
    expect(pick('DEMO05', 'sell', '2027-01-21')).toMatchObject({ open: false });
  });

  it('沒有成交或不知道轉換價時不編數字', () => {
    expect(pick('DEMO06', 'sell').amount).toBeNull();
    const unknown = { ...bond('DEMO06'), latest: { ...bond('DEMO06').latest, conversionValue: null, volume: null } };
    const [convert, sell] = choicesOf(unknown, events, TODAY);
    expect(convert).toMatchObject({ amount: null, note: '轉換價可能調整過，目前還沒有紀錄。' });
    expect(sell).toMatchObject({ amount: null, note: '可以向券商查詢目前的價格。' });
    const ending = { ...bond('DEMO02'), latest: { ...bond('DEMO02').latest, conversionValue: null } };
    expect(choicesOf(ending, events, TODAY).at(-1)!.note).toContain('之後不能再換成股票');
  });

  it('已下櫃的沒有選項，文字不建議買賣', () => {
    expect(choices('DEMO11')).toEqual([]);
    for (const item of all) expect(JSON.stringify(choicesOf(item, events, TODAY))).not.toMatch(/建議|應該|值得|便宜|划算/);
  });
});

describe('拿回本金', () => {
  it('先看贖回，再看賣回，最後看到期', () => {
    expect(paybackOf(bond('DEMO01'), null)).toEqual({ kind: 'put', date: '2027-01-15', price: 101 });
    expect(paybackOf(bond('DEMO06'), null)).toEqual({ kind: 'maturity', date: '2027-09-09', price: 100 });
  });

  it('買價可以打報價，也可以打一張的總價', () => {
    expect(parseCost('98.5')).toBe(98.5);
    expect(parseCost('98,500 元')).toBe(98.5);
    expect(parseCost('')).toBeNull();
    expect(parseCost(null)).toBeNull();
    for (const text of ['abc', '9', '5000', '-98', '98500000']) expect(parseCost(text)).toBe('invalid');
  });

  it('日期與時間長短', () => {
    expect(dayText('2027-01-15', TODAY)).toBe('1 月 15 日');
    expect(dayText('2028-01-15', TODAY)).toBe('2028 年 1 月 15 日');
    expect([0, 16, 192, 1096].map(spanText)).toEqual(['今天', '16 天', '6 個月', '3.0 年']);
  });
});

describe('一檔一線', () => {
  const titles = (code: string) => routeOf(bond(code), events, TODAY).map(({ title, kind }) => `${title} ${kind}`);

  it('每一站由早到晚', () => {
    expect(titles('DEMO01')).toEqual(['發行 start', '現在 now', '賣回日 act', '到期日 end']);
    expect(titles('DEMO05')).toEqual(['發行 start', '公告提前贖回 info', '現在 now', '最後交易日 info', '最後轉換日 last', '贖回日 cut']);
    expect(titles('DEMO04')).toEqual(['發行 start', '現在 now', '停止轉換 info', '轉換價調整 info', '賣回日 act', '到期日 end']);
    expect(titles('DEMO11')).toEqual(['發行 start', '下櫃 info']);
  });

  it('首頁的圖一檔只占一列', () => {
    const soon = soonBonds(all, events, TODAY);
    expect(soon.map(({ code }) => code)).toEqual(['DEMO04', 'DEMO01', 'DEMO05', 'DEMO08', 'DEMO02']);
    const called = soon.find(({ code }) => code === 'DEMO05')!;
    expect(called.marks.map(({ kind }) => kind)).toEqual(['info', 'cut']);
    expect(called.marks.at(-1)!.date).toBe('2027-01-29');
    expect(called.endsAt).toBeCloseTo(30 / 60);
    expect(soon[0]).toMatchObject({ endsAt: null, pause: { from: 9 / 60, to: 15 / 60 } });
    expect(windowTicks(TODAY).map(({ label }) => label)).toEqual(['1/15', '2/1', '2/15']);
  });
});

it('列表的檢視方式', () => {
  expect(parseView('theory')).toBe('theory');
  expect(parseView('toString')).toBe('payback');
  expect(VIEWS.payback.tabs).not.toContain('below-model');
});
