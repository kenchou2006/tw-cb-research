import { describe, expect, it } from 'vitest';
import { bondDeadlines, bondStatus, isNear, staleDays, taipeiToday, upcomingDeadlines } from '../src/lib/deadlines';
import { demoRepository as repository } from '../src/lib/demo-repository';
import type { BondEvent } from '../src/lib/types';

const TODAY = '2026-12-30';
const all = await repository.listBonds();
const events = await repository.listEvents({ from: TODAY });
const bond = (code: string) => all.find((item) => item.bond.code === code)!;
const kinds = (code: string, list: BondEvent[] = events, today = TODAY) =>
  bondDeadlines(bond(code), list, today).map(({ kind, date }) => `${kind} ${date}`);

describe('期限', () => {
  it('快到的期限由近到遠', () => {
    const soon = upcomingDeadlines(all, events, TODAY);
    expect(soon.map(({ code, kind, days }) => [code, kind, days])).toEqual([
      ['DEMO04', 'suspension', 9],
      ['DEMO01', 'put', 16],
      ['DEMO05', 'last_trading', 21],
      ['DEMO08', 'suspension', 21],
      ['DEMO02', 'maturity', 23],
      ['DEMO05', 'last_conversion', 29],
      ['DEMO05', 'redemption', 30],
    ]);
  });

  it('公告贖回後，不再列出贖回日以後的賣回與到期', () => {
    expect(kinds('DEMO05')).toEqual(['last_trading 2027-01-20', 'last_conversion 2027-01-28', 'redemption 2027-01-29']);
  });

  it('不知道贖回日時，也不列出賣回與到期', () => {
    const unknown = events.map((event) =>
      event.code === 'DEMO05' && event.type === 'call'
        ? { ...event, endDate: null, call: { lastTradingDate: null, lastConversionDate: null, redemptionPrice: null } }
        : event,
    );
    expect(kinds('DEMO05', unknown)).toEqual([]);
    expect(bondStatus(bond('DEMO05'), unknown, TODAY)).toMatchObject({ alert: '贖回中' });
  });

  it('停止轉換期間內，改列最後一天', () => {
    expect(kinds('DEMO04', events, '2027-01-10')[0]).toBe('suspension 2027-01-14');
    expect(kinds('DEMO04', events, '2027-01-15')[0]).toBe('put 2027-06-11');
  });

  it('寫出不處理的後果，只有少拿錢時才寫金額', () => {
    const idle = (code: string, kind: string) => bondDeadlines(bond(code), events, TODAY).find((item) => item.kind === kind)!.idle;
    expect(idle('DEMO05', 'last_conversion')).toContain('每張約少拿 44,260 元');
    expect(idle('DEMO02', 'maturity')).toContain('每張約少拿 13,890 元');
    expect(idle('DEMO10', 'maturity')).toBe('公司還本，一張拿回 100,000 元。');
    expect(idle('DEMO01', 'put')).toContain('公司不會自動還錢');
  });

  it('賣回日 60 天前就列出，其他期限 30 天', () => {
    const on = (today: string) => upcomingDeadlines(all, events, today).some(({ code, kind }) => code === 'DEMO01' && kind === 'put');
    expect(on('2026-11-15')).toBe(false); // 61 天前
    expect(on('2026-11-16')).toBe(true);
    expect(isNear({ kind: 'maturity', days: 31 })).toBe(false);
  });

  it('已下櫃的債券沒有期限', () => {
    expect(kinds('DEMO11')).toEqual([]);
    expect(bondStatus(bond('DEMO11'), events, TODAY)).toBeNull();
  });
});

describe('個別頁的提醒', () => {
  it('30 天內有期限才提醒', () => {
    expect(bondStatus(bond('DEMO05'), events, TODAY)!.alert).toBe('贖回中。最後轉換日是 1 月 28 日，還有 29 天');
    expect(bondStatus(bond('DEMO04'), events, TODAY)!.alert).toBe('1 月 8 日起停止轉換，還有 9 天');
    expect(bondStatus(bond('DEMO09'), events, TODAY)!.alert).toBeNull();
  });

  it('不建議買賣', () => {
    for (const item of all) {
      const text = JSON.stringify(bondStatus(item, events, TODAY));
      expect(text).not.toMatch(/建議|應該|值得|便宜|划算/);
    }
  });
});

describe('資料是否過期', () => {
  it('超過 5 天才提醒', () => {
    expect(staleDays('2026-12-30', '2027-01-04')).toBeNull();
    expect(staleDays('2026-12-30', '2027-01-05')).toBe(6);
  });

  it('用臺灣的日期', () => {
    expect(taipeiToday(new Date('2027-01-01T15:59:00Z'))).toBe('2027-01-01');
    expect(taipeiToday(new Date('2027-01-01T16:00:00Z'))).toBe('2027-01-02');
  });
});
