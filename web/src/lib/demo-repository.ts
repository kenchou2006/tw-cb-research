// 示範資料：全部由固定種子的亂數產生，公司、代號、價格與事件皆為虛構。
// 理論價用一個平滑函數湊出外形，不是研究的評價模型。

import { addDays, addMonths, yearsBetween } from './dates';
import { conversionPremium, conversionValue, priceDeviation } from './metrics';
import type { Repository } from './repository';
import type {
  Bond,
  BondEvent,
  BondSummary,
  CallTerm,
  ConversionPriceChange,
  DailyMetric,
  Explanation,
  FinancialReport,
  MarketDeviation,
  PutWindowPoint,
  ScenarioGrid,
  StudyResults,
} from './types';

const DATA_DATE = '2026-12-30';
const HISTORY_DAYS = 260;

interface Spec {
  id: string;
  company: string;
  issueDate: string;
  /** 從發行日起算第幾年可賣回；null 表示沒有賣回權 */
  putYear: number | null;
  issueAmount: number;
  remaining: number;
  guarantor: string | null;
  stockPrice: number;
  conversionPrice: number;
  volatility: number;
  creditSpread: number;
  /** 每天有成交的機率 */
  liquidity: number;
  /** 偏誤的長期平均 */
  bias: number;
  reset?: { effectiveDate: string; price: number; reason: ConversionPriceChange['reason'] };
  suspension?: { startDate: string; endDate: string };
  /** 同一家公司先前發行的債券編號，股價沿用那一檔 */
  sameCompanyAs?: string;
  /** 示範財報的流動比中心值，省略時由信用利差推得 */
  currentRatio?: number;
  /** 已公告、尚未完成的贖回 */
  call?: { announced: string; redemption: string; lastTradingDate: string; lastConversionDate: string };
  /** 提前贖回後的下櫃日 */
  calledOn?: string;
}

// 發行期間一律 3 年
const SPECS: Spec[] = [
  { id: '01', company: '甲電子', issueDate: '2025-01-15', putYear: 2, issueAmount: 1.5e9, remaining: 0.82, guarantor: null, stockPrice: 62, conversionPrice: 58, volatility: 0.38, creditSpread: 0.021, liquidity: 0.95, bias: -0.02, reset: { effectiveDate: '2026-08-05', price: 55.4, reason: 'dividend' } },
  { id: '02', company: '乙材料', issueDate: '2024-01-22', putYear: 2, issueAmount: 8e8, remaining: 0.35, guarantor: '示範銀行', stockPrice: 41, conversionPrice: 36, volatility: 0.31, creditSpread: 0.012, liquidity: 0.7, bias: 0.01 },
  { id: '03', company: '丙生技', issueDate: '2026-10-19', putYear: 2, issueAmount: 6e8, remaining: 1, guarantor: null, stockPrice: 118, conversionPrice: 126, volatility: 0.46, creditSpread: 0.034, liquidity: 0.9, bias: 0.035 },
  { id: '04', company: '丁航運', issueDate: '2025-06-11', putYear: 2, issueAmount: 2e9, remaining: 0.97, guarantor: null, stockPrice: 27, conversionPrice: 33.5, volatility: 0.35, creditSpread: 0.028, liquidity: 0.55, bias: -0.045, reset: { effectiveDate: '2027-01-12', price: 31.8, reason: 'capital_change' }, suspension: { startDate: '2027-01-08', endDate: '2027-01-14' }, currentRatio: 0.9 },
  { id: '05', company: '戊光電', issueDate: '2025-03-03', putYear: 2, issueAmount: 1e9, remaining: 0.64, guarantor: null, stockPrice: 88, conversionPrice: 61, volatility: 0.42, creditSpread: 0.025, liquidity: 0.98, bias: -0.008, call: { announced: '2026-12-29', redemption: '2027-01-29', lastTradingDate: '2027-01-20', lastConversionDate: '2027-01-28' } },
  { id: '06', company: '己營建', issueDate: '2024-09-09', putYear: null, issueAmount: 5e8, remaining: 0.99, guarantor: '示範銀行', stockPrice: 19, conversionPrice: 27.2, volatility: 0.22, creditSpread: 0.015, liquidity: 0.2, bias: -0.03 },
  { id: '07', company: '庚機械', issueDate: '2026-11-25', putYear: 2, issueAmount: 7e8, remaining: 1, guarantor: null, stockPrice: 74, conversionPrice: 79, volatility: 0.33, creditSpread: 0.023, liquidity: 0.92, bias: 0.05 },
  { id: '08', company: '辛食品', issueDate: '2025-08-18', putYear: 2, issueAmount: 4e8, remaining: 0.9, guarantor: null, stockPrice: 53, conversionPrice: 55, volatility: 0.2, creditSpread: 0.018, liquidity: 0.4, bias: -0.015, suspension: { startDate: '2027-01-20', endDate: '2027-02-02' } },
  { id: '09', company: '壬網通', issueDate: '2025-11-05', putYear: 2, issueAmount: 1.2e9, remaining: 0.93, guarantor: null, stockPrice: 146, conversionPrice: 138, volatility: 0.44, creditSpread: 0.022, liquidity: 0.97, bias: 0.012 },
  { id: '10', company: '癸紡織', issueDate: '2024-04-02', putYear: 2, issueAmount: 3e8, remaining: 0.58, guarantor: '示範證券', stockPrice: 22, conversionPrice: 24.6, volatility: 0.24, creditSpread: 0.016, liquidity: 0.3, bias: -0.025 },
  { id: '11', company: '子鋼鐵', issueDate: '2023-10-16', putYear: 2, issueAmount: 9e8, remaining: 0, guarantor: null, stockPrice: 48, conversionPrice: 30, volatility: 0.3, creditSpread: 0.02, liquidity: 0.85, bias: -0.005, calledOn: '2026-07-15' },
  { id: '12', company: '甲電子', sameCompanyAs: '01', issueDate: '2025-07-10', putYear: 2, issueAmount: 6e8, remaining: 0.95, guarantor: null, stockPrice: 62, conversionPrice: 71, volatility: 0.38, creditSpread: 0.021, liquidity: 0.6, bias: -0.035 },
];

function random(seed: number): () => number {
  let state = seed;
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const round = (value: number, digits = 2) => Number(value.toFixed(digits));

/** 只排除週末，不處理國定假日 */
function weekdaysUntil(end: string, count: number): string[] {
  const days: string[] = [];
  for (let day = end; days.length < count; day = addDays(day, -1)) {
    const weekday = new Date(`${day}T00:00:00Z`).getUTCDay();
    if (weekday !== 0 && weekday !== 6) days.unshift(day);
  }
  return days;
}

/** 只求外形合理的平滑函數，不是評價模型 */
function demoPrice(value: number, volatility: number, creditSpread: number, years: number) {
  const floor = 100 * Math.exp(-(0.015 + creditSpread) * years);
  const width = 60 * volatility * Math.sqrt(years);
  const moneyness = (value - floor) / width;
  return {
    theoreticalPrice: round(floor + width * Math.log1p(Math.exp(moneyness))),
    delta: round(1 / (1 + Math.exp(-moneyness)), 3),
  };
}

const QUARTERS = [
  { year: 2025, quarter: 3, publishedDate: '2025-11-14' },
  { year: 2025, quarter: 4, publishedDate: '2026-03-31' },
  { year: 2026, quarter: 1, publishedDate: '2026-05-15' },
  { year: 2026, quarter: 2, publishedDate: '2026-08-14' },
  { year: 2026, quarter: 3, publishedDate: '2026-11-13' },
];

function demoFinancials(spec: Spec, index: number): FinancialReport[] {
  const next = random(5000 + index);
  const vary = (center: number, spread: number) => round(center + (next() - 0.5) * spread, 4);
  const currentLiabilities = spec.issueAmount * 1.5;
  return QUARTERS.map((quarter) => {
    const operatingMargin = vary(0.2 - 4 * spec.creditSpread, 0.03);
    const debtRatio = vary(0.25 + 10 * spec.creditSpread, 0.04);
    const currentRatio = vary(spec.currentRatio ?? 2.4 - 30 * spec.creditSpread, 0.2);
    return {
      ...quarter,
      debtRatio,
      currentRatio,
      currentAssets: Math.round(currentLiabilities * currentRatio),
      currentLiabilities,
      operatingMargin,
      netMargin: round(operatingMargin * 0.8, 4),
    };
  });
}

interface DemoBond {
  summary: BondSummary;
  history: DailyMetric[];
  conversionPrices: ConversionPriceChange[];
  callTerms: CallTerm[];
  explanation: Explanation | null;
  scenarios: ScenarioGrid | null;
  financials: FinancialReport[];
  putDate: string | null;
  events: BondEvent[];
}

function build(spec: Spec, index: number): DemoBond {
  const next = random(1000 + index);
  const normalFrom = (uniform: () => number) => () =>
    Math.sqrt(-2 * Math.log(1 - uniform())) * Math.cos(2 * Math.PI * uniform());
  const normal = normalFrom(next);
  const stockId = spec.sameCompanyAs ?? spec.id;
  const stockNormal = spec.sameCompanyAs ? normalFrom(random(1000 + SPECS.findIndex(({ id }) => id === stockId))) : normal;

  const maturityDate = addMonths(spec.issueDate, 36);
  const putDate = spec.putYear === null ? null : addMonths(spec.issueDate, 12 * spec.putYear);
  const hasFuturePut = putDate !== null && putDate >= DATA_DATE;
  const bond: Bond = {
    code: `DEMO${spec.id}`,
    name: `示範${spec.company}${spec.sameCompanyAs ? '二' : '一'}`,
    stockId: `D${stockId}`,
    stockName: `示範${spec.company}`,
    issueDate: spec.issueDate,
    maturityDate,
    delistedDate: spec.calledOn ?? null,
    conversionStartDate: addMonths(spec.issueDate, 3),
    conversionEndDate: maturityDate,
    issueConversionPrice: spec.conversionPrice,
    couponRate: 0,
    maturityPrice: 100,
    issueAmount: spec.issueAmount,
    outstandingAmount: spec.issueAmount * spec.remaining,
    isSecured: spec.guarantor !== null,
    guarantor: spec.guarantor,
    nextPutDate: hasFuturePut ? putDate : null,
    nextPutPrice: hasFuturePut ? 101 : null,
  };

  const conversionPrices: ConversionPriceChange[] = [
    { effectiveDate: spec.issueDate, price: spec.conversionPrice, reason: 'issue' },
    ...(spec.reset ? [spec.reset] : []),
  ];

  // 股價由最後一天往回推，讓最新價格落在設定值
  const dates = weekdaysUntil(DATA_DATE, HISTORY_DAYS);
  const stock: number[] = [spec.stockPrice];
  while (stock.length < dates.length) {
    stock.unshift(stock[0]! / Math.exp((spec.volatility / Math.sqrt(252)) * stockNormal()));
  }

  const yearsToHorizon = (date: string) => Math.max(yearsBetween(date, putDate !== null && putDate > date ? putDate : maturityDate), 0.02);

  let noise = 0;
  const history = dates.flatMap((date, i): DailyMetric[] => {
    noise = 0.94 * noise + 0.006 * normal();
    const isTraded = next() < spec.liquidity;
    if (date < spec.issueDate || (spec.calledOn && date >= spec.calledOn)) return [];

    const stockClose = round(stock[i]!);
    const conversionPrice = conversionPrices.findLast((change) => change.effectiveDate <= date)!.price;
    const value = conversionValue(stockClose, conversionPrice);
    const { theoreticalPrice, delta } = demoPrice(value, spec.volatility, spec.creditSpread, yearsToHorizon(date));
    const close = isTraded ? round(theoreticalPrice * (1 + spec.bias + noise), 1) : null;

    return [
      {
        date,
        close,
        volume: isTraded ? 1 + Math.floor(next() * 400 * spec.liquidity ** 2) : 0,
        stockClose,
        stockAdjustedClose: stockClose,
        conversionPrice,
        conversionValue: round(value),
        premium: conversionPremium(close, value),
        theoreticalPrice,
        delta,
        volatility: spec.volatility,
        creditSpread: spec.creditSpread,
        deviation: priceDeviation(close, theoreticalPrice),
      },
    ];
  });

  const trades = history.filter((day) => day.close !== null);
  const lastTraded = trades.at(-1);
  const previousTrade = trades.at(-2);
  const latest = history.at(-1)!;
  const currentConversionPrice = conversionPrices.findLast((change) => change.effectiveDate <= latest.date)!.price;
  const callWindow = { startDate: addMonths(spec.issueDate, 3), endDate: addDays(maturityDate, -40) };
  const event = (type: BondEvent['type'], startDate: string, endDate: string | null, note: string | null, call: BondEvent['call'] = null): BondEvent => ({
    code: bond.code,
    bondName: bond.name,
    type,
    startDate,
    endDate,
    note,
    call,
  });

  return {
    summary: {
      bond,
      latest,
      lastTrade: lastTraded ? { date: lastTraded.date, close: lastTraded.close! } : null,
      priceChange: latest.close !== null && previousTrade ? latest.close / previousTrade.close! - 1 : null,
    },
    history,
    conversionPrices,
    callTerms: [
      { kind: 'price_trigger', ...callWindow, triggerRatio: 1.3, triggerDays: 30, redemptionPrice: 100 },
      { kind: 'small_balance', ...callWindow, triggerRatio: 0.1, triggerDays: null, redemptionPrice: 100 },
    ],
    explanation: lastTraded ? explain(spec, lastTraded, normal, hasFuturePut) : null,
    scenarios: spec.calledOn
      ? null
      : {
          date: latest.date,
          points: [-0.2, -0.1, 0, 0.1, 0.2].flatMap((stockChange) =>
            [-0.05, 0, 0.05].flatMap((volatilityChange) =>
              [-0.01, 0, 0.01].map((creditSpreadChange) => ({
                stockChange,
                volatilityChange,
                creditSpreadChange,
                theoreticalPrice: demoPrice(
                  conversionValue(spec.stockPrice * (1 + stockChange), currentConversionPrice),
                  spec.volatility + volatilityChange,
                  spec.creditSpread + creditSpreadChange,
                  yearsToHorizon(latest.date),
                ).theoreticalPrice,
              })),
            ),
          ),
        },
    financials: demoFinancials(spec, index),
    putDate,
    events: [
      event('listing', spec.issueDate, null, null),
      ...(spec.calledOn
        ? [event('call', addDays(spec.calledOn, -30), spec.calledOn, '贖回價 100 元', { lastTradingDate: null, lastConversionDate: null, redemptionPrice: 100 }), event('delisting', spec.calledOn, null, '提前贖回')]
        : [event('maturity', maturityDate, null, '到期贖回價 100 元')]),
      ...(spec.call
        ? [
            event('call', spec.call.announced, spec.call.redemption, `贖回價 100 元，最後轉換日 ${spec.call.lastConversionDate}`, {
              lastTradingDate: spec.call.lastTradingDate,
              lastConversionDate: spec.call.lastConversionDate,
              redemptionPrice: 100,
            }),
          ]
        : []),
      ...(putDate ? [event('put', putDate, null, '賣回價 101 元')] : []),
      ...(spec.reset
        ? [event('conversion_price_change', spec.reset.effectiveDate, null, `${spec.conversionPrice} 元調整為 ${spec.reset.price} 元`)]
        : []),
      ...(spec.suspension ? [event('conversion_suspension', spec.suspension.startDate, spec.suspension.endDate, null)] : []),
    ],
  };
}

function explain(spec: Spec, day: DailyMetric, normal: () => number, hasFuturePut: boolean): Explanation {
  const baseValue = -0.005;
  const predictedDeviation = round(day.deviation! + 0.004 * normal(), 4);
  const raw = [
    { feature: '成交頻率', shapValue: round((spec.liquidity - 0.7) * 0.05, 4) },
    { feature: '信用利差', shapValue: round((0.021 - spec.creditSpread) * 0.9, 4) },
    { feature: '歷史波動度', shapValue: round((0.33 - spec.volatility) * 0.08, 4) },
    { feature: '餘額規模', shapValue: round((spec.remaining - 0.8) * 0.03, 4) },
    { feature: '轉換溢價率', shapValue: round(0.006 * normal(), 4) },
  ];
  // 最後一項吸收差額，讓總和等於預測值
  const rest = predictedDeviation - baseValue - raw.reduce((sum, item) => sum + item.shapValue, 0);
  return {
    date: day.date,
    baseValue,
    predictedDeviation,
    contributions: [...raw, { feature: hasFuturePut ? '距離賣回日' : '剩餘年限', shapValue: round(rest, 4) }].sort(
      (a, b) => Math.abs(b.shapValue) - Math.abs(a.shapValue),
    ),
  };
}

// 刻意使用整齊的數字，讓人一眼看出不是估計結果
const STUDY: StudyResults = {
  convergence: [20, 60].flatMap((horizon) =>
    (['all', 'liquid', 'illiquid', 'low_spread', 'high_spread', 'stable', 'unstable'] as const).map((group, i) => {
      const beta = round(-(horizon / 100) - [0, 0.1, -0.1, 0.05, -0.05, 0.1, -0.1][i]!, 4);
      return {
        horizon,
        group,
        beta,
        standardError: 0.05,
        low: round(beta - 0.1, 4),
        high: round(beta + 0.1, 4),
        observations: i === 0 ? 1000 : 500,
      };
    }),
  ),
  regressions: [
    { study: '影響因素：全部變數', variable: '信用利差', coefficient: -0.01, low: -0.02, high: 0, observations: 1000 },
    { study: '影響因素：全部變數', variable: '無成交日比例', coefficient: -0.02, low: -0.03, high: -0.01, observations: 1000 },
    { study: '股債參與程度：日報酬', variable: '上漲', coefficient: 0.6, low: 0.5, high: 0.7, observations: 1000 },
    { study: '股債參與程度：日報酬', variable: '下跌', coefficient: 0.4, low: 0.3, high: 0.5, observations: 1000 },
  ],
  portfolios: [20, 60].flatMap((horizon) =>
    [1, 2, 3, 4, 5].map((quintile) => {
      const grossReturn = ((6 - quintile) * horizon) / 10000;
      return { horizon, quintile, grossReturn, netReturn: round(grossReturn - 0.005, 4) };
    }),
  ),
  models: [
    { name: '固定效果迴歸', outOfSampleR2: 0.1, meanAbsoluteError: 0.03 },
    { name: 'LightGBM', outOfSampleR2: 0.2, meanAbsoluteError: 0.02 },
  ],
};

let cache: Map<string, DemoBond> | undefined;
const bonds = () => (cache ??= new Map(SPECS.map(build).map((item) => [item.summary.bond.code, item])));

export const demoRepository: Repository = {
  async getMeta() {
    return {
      isDemo: true,
      hasBondQuotes: true,
      dataDate: DATA_DATE,
      today: DATA_DATE,
      sources: [{ name: '示範資料', attribution: '由程式產生的虛構資料，不對應任何真實公司或債券。', url: null, dataDate: DATA_DATE }],
      models: [
        { kind: 'valuation', version: '示範（尚無模型）', trainEndDate: null },
        { kind: 'deviation', version: '示範（尚無模型）', trainEndDate: null },
        { kind: 'study', version: '示範（尚未估計）', trainEndDate: null },
      ],
    };
  },
  async listBonds() {
    return [...bonds().values()].map((item) => item.summary);
  },
  async getBond(code) {
    return bonds().get(code)?.summary ?? null;
  },
  async getHistory(code) {
    return bonds().get(code)?.history ?? [];
  },
  async getConversionPrices(code) {
    return bonds().get(code)?.conversionPrices ?? [];
  },
  async getCallTerms(code) {
    return bonds().get(code)?.callTerms ?? [];
  },
  async getExplanation(code) {
    return bonds().get(code)?.explanation ?? null;
  },
  async getScenarios(code) {
    return bonds().get(code)?.scenarios ?? null;
  },
  async getFinancials(stockId) {
    return [...bonds().values()].find((item) => item.summary.bond.stockId === stockId)?.financials ?? [];
  },
  async getPutWindow() {
    const byOffset = new Map<number, number[]>();
    for (const { history, putDate } of bonds().values()) {
      if (putDate === null) continue;
      const putIndex = history.findIndex((day) => day.date >= putDate);
      // 還沒到賣回日，或賣回日早於資料起點
      if (putIndex <= 0) continue;
      for (const [index, { deviation }] of history.entries()) {
        const offset = index - putIndex;
        if (deviation === null || offset < -60 || offset > 60) continue;
        byOffset.set(offset, [...(byOffset.get(offset) ?? []), deviation]);
      }
    }
    return [...byOffset]
      .sort(([a], [b]) => a - b)
      .map(([offset, values]): PutWindowPoint => ({
        offset,
        averageDeviation: values.reduce((sum, value) => sum + value, 0) / values.length,
        averageAbsoluteDeviation: values.reduce((sum, value) => sum + Math.abs(value), 0) / values.length,
        count: values.length,
      }));
  },
  async getMarketDeviation() {
    const byDate = new Map<string, number[]>();
    for (const { history } of bonds().values()) {
      for (const { date, deviation } of history) {
        if (deviation !== null) byDate.set(date, [...(byDate.get(date) ?? []), deviation]);
      }
    }
    return [...byDate]
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([date, values]): MarketDeviation => {
        const sorted = values.toSorted((a, b) => a - b);
        const middle = sorted.length / 2;
        return {
          date,
          average: values.reduce((sum, value) => sum + value, 0) / values.length,
          median: (sorted[Math.ceil(middle) - 1]! + sorted[Math.floor(middle)]!) / 2,
          count: values.length,
        };
      });
  },
  async getFactorImportance() {
    const totals = new Map<string, number[]>();
    for (const { explanation } of bonds().values()) {
      for (const { feature, shapValue } of explanation?.contributions ?? []) {
        totals.set(feature, [...(totals.get(feature) ?? []), Math.abs(shapValue)]);
      }
    }
    return [...totals]
      .map(([feature, values]) => ({
        feature,
        meanAbsoluteShap: values.reduce((sum, value) => sum + value, 0) / values.length,
      }))
      .sort((a, b) => b.meanAbsoluteShap - a.meanAbsoluteShap);
  },
  async getStudyResults() {
    return STUDY;
  },
  async listEvents({ from, to, code }) {
    return [...bonds().values()]
      .flatMap((item) => item.events)
      .filter(
        (event) =>
          (!code || event.code === code) &&
          (!from || (event.endDate ?? event.startDate) >= from) &&
          (!to || event.startDate <= to),
      )
      .sort((a, b) => a.startDate.localeCompare(b.startDate) || a.code.localeCompare(b.code));
  },
};
