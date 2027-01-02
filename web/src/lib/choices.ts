import { activeNotice, idleOutcome } from './checks';
import { daysBetween } from './dates';
import { bondDeadlines, DEADLINE_DAYS, PUT_DEADLINE_DAYS } from './deadlines';
import { formatNumber } from './format';
import { dayText, paybackOf, perBond } from './payback';
import type { BondEvent, BondSummary } from './types';

/** 持有人手上這張債券的一種去處。只列出事實，順序固定，不代表推薦 */
export interface Choice {
  key: 'put' | 'convert' | 'sell' | 'hold';
  action: string;
  /** 什麼時候可以做，或什麼時候會發生 */
  when: string;
  /** 一張拿到多少元；不知道時為 null */
  amount: number | null;
  note: string;
  /** 現在能不能做 */
  open: boolean;
}

export function choicesOf(summary: BondSummary, events: BondEvent[], today: string): Choice[] {
  const { bond, latest, lastTrade } = summary;
  if (bond.delistedDate !== null) return [];
  const own = events.filter(({ code }) => code === bond.code);
  const notice = activeNotice(own, today);
  const day = (date: string) => dayText(date, today);
  const payback = paybackOf(summary, notice);
  const choices: Choice[] = [];

  if (payback.kind === 'put' && payback.date !== null) {
    choices.push({
      key: 'put',
      action: '申請賣回給公司',
      when: daysBetween(today, payback.date) <= PUT_DEADLINE_DAYS ? `${day(payback.date)}是賣回日，要在這之前申請` : `${day(payback.date)}才能賣回，要提前申請`,
      amount: perBond(payback.price),
      note: '向你的券商申請，券商的收件期限會更早。',
      open: true,
    });
  }

  const { conversion } = idleOutcome(summary, notice, null, today);
  const suspension = own.find(({ type, endDate, startDate }) => type === 'conversion_suspension' && (endDate ?? startDate) >= today);
  const suspended = suspension !== undefined && suspension.startDate <= today;
  const pause =
    suspension && !suspended && bondDeadlines(summary, own, today).some(({ kind, days }) => kind === 'suspension' && days <= DEADLINE_DAYS)
      ? `${day(suspension.startDate)}${suspension.endDate ? `到 ${day(suspension.endDate)}` : '起'}不能申請。`
      : '';
  const last = notice ? notice.lastConversionDate : bond.conversionEndDate;
  choices.push({
    key: 'convert',
    action: `換成${bond.stockName}的股票`,
    when:
      conversion === 'not_started'
        ? `${day(bond.conversionStartDate!)}才開始可以換`
        : conversion === 'ended'
          ? '已經過了最後轉換日'
          : suspended
            ? `停止轉換中${suspension.endDate ? `，到 ${day(suspension.endDate)}` : ''}`
            : last
              ? `最晚 ${day(last)}申請`
              : '最後轉換日還沒有資料',
    amount: perBond(latest.conversionValue),
    note:
      latest.conversionValue === null
        ? '轉換價可能調整過，目前還沒有紀錄。'
        : `用 ${day(latest.date)}的股價 ${formatNumber(latest.stockClose)} 元計算，會跟著股價變動。${pause}`,
    open: conversion === 'open' && !suspended,
  });

  const tradingEnded = notice?.lastTradingDate != null && notice.lastTradingDate < today;
  choices.push({
    key: 'sell',
    action: '在市場賣掉',
    when: tradingEnded ? '已經過了最後交易日' : notice?.lastTradingDate ? `最晚 ${day(notice.lastTradingDate)}` : '交易日都可以，但不一定有人買',
    amount: perBond(latest.close),
    note:
      latest.close !== null
        ? `${day(latest.date)}的收盤價。`
        : latest.volume === null
          ? '可以向券商查詢目前的價格。'
          : `${day(latest.date)}沒有成交。${lastTrade ? `最近一次是 ${day(lastTrade.date)}，一張 ${formatNumber(perBond(lastTrade.close), 0)} 元。` : ''}`,
    open: !tradingEnded,
  });

  // 到期日就是最後轉換日時，不處理會失去轉換的機會，差額直接寫出來
  const { lossPerBond } = idleOutcome(summary, notice, notice ? notice.redemptionPrice : bond.maturityPrice, today);
  const ending = bondDeadlines(summary, own, today)[0];
  const showLoss = (notice !== null || (ending?.kind === 'maturity' && ending.days <= DEADLINE_DAYS)) && lossPerBond !== null && lossPerBond > 0;
  // 快到期或贖回中，但算不出換股值多少時，仍然提醒之後不能再換
  const unknown = (notice !== null || (ending?.kind === 'maturity' && ending.days <= DEADLINE_DAYS)) && conversion === 'open' && latest.conversionValue === null;
  const loss = showLoss ? `比現在換成股票少 ${formatNumber(lossPerBond, 0)} 元。` : unknown ? '之後不能再換成股票。換股值多少還算不出來，可能比較多。' : '';
  choices.push({
    key: 'hold',
    action: '什麼都不做',
    when: notice
      ? notice.redemptionDate
        ? `${day(notice.redemptionDate)}被公司贖回`
        : '會被公司贖回，日期還沒有資料'
      : `${day(bond.maturityDate)}到期，公司還本`,
    amount: perBond(notice ? notice.redemptionPrice : bond.maturityPrice),
    note: notice
      ? loss || '公司用贖回價收回債券。'
      : payback.kind === 'put'
        ? '賣回日那天公司不會自動還錢，你會繼續持有到到期。'
        : loss || '不用申請，公司到期會付錢。',
    open: true,
  });
  return choices;
}
