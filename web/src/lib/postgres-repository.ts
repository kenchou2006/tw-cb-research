import { Client, types, type QueryResultRow } from 'pg';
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
  Meta,
  ModelVersion,
  PutWindowPoint,
  ScenarioGrid,
  StudyResults,
} from './types';

// 日期保持 YYYY-MM-DD 字串；numeric 與 bigint 轉成 number（金額都在安全整數範圍內）
const PARSERS: Record<number, (text: string) => unknown> = {
  [types.builtins.DATE]: (text) => text,
  [types.builtins.NUMERIC]: Number,
  [types.builtins.INT8]: Number,
};
const parsers = {
  getTypeParser: ((oid: number, format?: 'text' | 'binary') =>
    PARSERS[oid] ?? types.getTypeParser(oid, format as 'text')) as typeof types.getTypeParser,
};

type Query = <Row extends QueryResultRow>(sql: string, values?: unknown[]) => Promise<Row[]>;

/** 第一次查詢時才連線，查詢依序執行（pg 的連線不能同時執行多個查詢） */
function createQuery(connectionString: string): Query {
  const client = new Client({ connectionString, types: parsers });
  // 連線中斷時，等待中的查詢會收到錯誤；沒有這個監聽器的話整個程式會停止
  client.on('error', (error) => console.error('資料庫連線中斷', error.message));
  let connected: Promise<unknown> | undefined;
  let last: Promise<unknown> = Promise.resolve();
  return async <Row extends QueryResultRow>(sql: string, values: unknown[] = []) => {
    connected ??= client.connect();
    const result = last.then(() => connected).then(() => client.query<Row>(sql, values));
    last = result.catch(() => {});
    return (await result).rows;
  };
}

const METRIC_COLUMNS = `trade_date as "date", close, volume, stock_close as "stockClose",
  stock_adjusted_close as "stockAdjustedClose", conversion_price as "conversionPrice",
  conversion_value as "conversionValue", conversion_premium as "premium",
  theoretical_price as "theoreticalPrice", delta, volatility, credit_spread as "creditSpread", deviation`;

const EMPTY_METRIC: Omit<DailyMetric, 'date'> = {
  close: null,
  volume: null,
  stockClose: null,
  stockAdjustedClose: null,
  conversionPrice: null,
  conversionValue: null,
  premium: null,
  theoreticalPrice: null,
  delta: null,
  volatility: null,
  creditSpread: null,
  deviation: null,
};

// $1：有沒有可轉債行情。沒有時不必逐日尋找最近一次成交
// $2：只查一檔時的代號，否則為 null
const SUMMARY_SQL = `
  select b.bond_code as "code", b.name, b.stock_id as "stockId", b.stock_name as "stockName",
         b.issue_date as "issueDate", b.maturity_date as "maturityDate", b.delisted_date as "delistedDate",
         b.conversion_start_date as "conversionStartDate", b.conversion_end_date as "conversionEndDate",
         b.coupon_rate as "couponRate", b.maturity_redemption_price as "maturityPrice",
         b.issue_amount as "issueAmount", b.outstanding_amount as "outstandingAmount",
         b.is_secured as "isSecured", b.guarantor, b.issue_conversion_price as "issueConversionPrice",
         b.next_put_date as "nextPutDate", b.next_put_price as "nextPutPrice",
         to_json(latest) as latest, last_trade.trade_date as "lastTradeDate", last_trade.close as "lastTradeClose",
         case when (latest.close) is not null then latest.close / previous.close - 1 end as "priceChange"
  from web.bond b
  left join lateral (
    select ${METRIC_COLUMNS} from web.bond_daily_metric m
    where m.bond_code = b.bond_code order by m.trade_date desc limit 1
  ) latest on true
  left join lateral (
    select m.trade_date, m.close from web.bond_daily_metric m
    where $1::boolean and m.bond_code = b.bond_code and m.close is not null order by m.trade_date desc limit 1
  ) last_trade on true
  left join lateral (
    select m.close from web.bond_daily_metric m
    where $1::boolean and m.bond_code = b.bond_code and m.close is not null and m.trade_date < last_trade.trade_date
    order by m.trade_date desc limit 1
  ) previous on true
  where $2::text is null or b.bond_code = $2
  order by b.bond_code`;

type SummaryRow = Bond & {
  latest: DailyMetric | null;
  lastTradeDate: string | null;
  lastTradeClose: number | null;
  priceChange: number | null;
};

const taipeiToday = () => new Date().toLocaleDateString('sv-SE', { timeZone: 'Asia/Taipei' });

/** 每個請求建立一個；連線由 Hyperdrive 在請求結束時回收 */
export function createPostgresRepository(connectionString: string): Repository {
  const query = createQuery(connectionString);
  let meta: Promise<Meta> | undefined;

  async function loadMeta(): Promise<Meta> {
    const [dates] = await query<{ stockDate: string | null; bondDate: string | null }>(
      'select stock_date as "stockDate", bond_date as "bondDate" from web.quote_date',
    );
    const sources = await query<Meta['sources'][number]>(
      `select s.name, s.attribution, s.url, t.data_date as "dataDate"
       from web.data_source s left join web.data_status t using (source_id) order by s.source_id`,
    );
    const models = await query<ModelVersion>(
      `select kind, model_version as "version", train_end_date as "trainEndDate" from web.model_version
       order by array_position(array['valuation', 'deviation', 'study'], kind)`,
    );
    return {
      isDemo: false,
      hasBondQuotes: dates!.bondDate !== null,
      dataDate: [dates!.stockDate, dates!.bondDate].reduce((a, b) => (b !== null && (a === null || b > a) ? b : a)) ?? taipeiToday(),
      sources,
      models,
    };
  }
  const getMeta = () => (meta ??= loadMeta());

  async function summaries(code: string | null): Promise<BondSummary[]> {
    const { hasBondQuotes, dataDate } = await getMeta();
    const rows = await query<SummaryRow>(SUMMARY_SQL, [hasBondQuotes, code]);
    return rows.map(({ latest, lastTradeDate, lastTradeClose, priceChange, ...bond }) => ({
      bond,
      latest: latest ?? { date: dataDate, ...EMPTY_METRIC },
      lastTrade: lastTradeDate !== null && lastTradeClose !== null ? { date: lastTradeDate, close: lastTradeClose } : null,
      priceChange,
    }));
  }

  return {
    getMeta,
    listBonds: () => summaries(null),
    getBond: async (code) => (await summaries(code))[0] ?? null,
    getHistory: (code) =>
      query<DailyMetric>(`select ${METRIC_COLUMNS} from web.bond_daily_metric where bond_code = $1 order by trade_date`, [code]),
    getConversionPrices: (code) =>
      query<ConversionPriceChange>(
        `select effective_date as "effectiveDate", price, reason from web.conversion_price
         where bond_code = $1 order by effective_date`,
        [code],
      ),
    getCallTerms: (code) =>
      query<CallTerm>(
        `select kind, start_date as "startDate", end_date as "endDate", trigger_ratio as "triggerRatio",
                trigger_days as "triggerDays", redemption_price as "redemptionPrice"
         from web.call_term where bond_code = $1 order by kind, start_date`,
        [code],
      ),
    async getExplanation(code) {
      const rows = await query<Omit<Explanation, 'contributions'> & { feature: string; shapValue: number }>(
        `select trade_date as "date", base_value as "baseValue", predicted_deviation as "predictedDeviation",
                feature, shap_value as "shapValue"
         from web.deviation_contribution
         where bond_code = $1
           and trade_date = (select max(trade_date) from web.deviation_contribution where bond_code = $1)
         order by abs(shap_value) desc, feature`,
        [code],
      );
      const first = rows[0];
      if (!first) return null;
      const { date, baseValue, predictedDeviation } = first;
      return {
        date,
        baseValue,
        predictedDeviation,
        contributions: rows.map(({ feature, shapValue }) => ({ feature, shapValue })),
      };
    },
    async getScenarios(code) {
      const rows = await query<ScenarioGrid['points'][number] & { date: string }>(
        `select trade_date as "date", stock_change as "stockChange", volatility_change as "volatilityChange",
                credit_spread_change as "creditSpreadChange", theoretical_price as "theoreticalPrice"
         from web.valuation_scenario s
         where bond_code = $1
           and trade_date = (select max(trade_date) from web.valuation_scenario where bond_code = $1)
           and exists (select from web.bond b where b.bond_code = $1 and b.delisted_date is null)
         order by 2, 3, 4`,
        [code],
      );
      return rows[0] ? { date: rows[0].date, points: rows.map(({ date: _, ...point }) => point) } : null;
    },
    getFinancials: (stockId) =>
      query<FinancialReport>(
        `select fiscal_year as "year", fiscal_quarter as "quarter", published_date as "publishedDate",
                debt_ratio as "debtRatio", current_ratio as "currentRatio",
                operating_margin as "operatingMargin", net_margin as "netMargin",
                current_assets as "currentAssets", current_liabilities as "currentLiabilities"
         from web.company_financial where stock_id = $1 order by fiscal_year, fiscal_quarter`,
        [stockId],
      ),
    listEvents: ({ from, to, code }) =>
      query<BondEvent>(
        `select e.bond_code as "code", b.name as "bondName", e.event_type as "type",
                e.start_date as "startDate", e.end_date as "endDate", e.note,
                case when e.event_type = 'call' then json_build_object(
                  'lastTradingDate', e.last_trading_date, 'lastConversionDate', e.last_conversion_date,
                  'redemptionPrice', e.redemption_price) end as "call"
         from web.bond_event e join web.bond b using (bond_code)
         where ($1::date is null or coalesce(e.end_date, case when e.event_type = 'call' then coalesce(b.delisted_date, 'infinity') end, e.start_date) >= $1)
           and ($2::date is null or e.start_date <= $2)
           and ($3::text is null or e.bond_code = $3)
         order by e.start_date, e.bond_code, e.event_type`,
        [from ?? null, to ?? null, code || null],
      ),
    getMarketDeviation: () =>
      query<MarketDeviation>(
        `select trade_date as "date", average, median, bond_count as "count" from web.market_deviation order by trade_date`,
      ),
    getFactorImportance: () =>
      query<{ feature: string; meanAbsoluteShap: number }>(
        `select feature, mean_absolute_shap as "meanAbsoluteShap" from web.factor_importance order by 2 desc`,
      ),
    getPutWindow: () =>
      query<PutWindowPoint>(
        `select day_offset as "offset", average_deviation as "averageDeviation",
                average_absolute_deviation as "averageAbsoluteDeviation", bond_count as "count"
         from web.put_window order by day_offset`,
      ),
    async getStudyResults(): Promise<StudyResults> {
      return {
        convergence: await query<StudyResults['convergence'][number]>(
          `select horizon_days as "horizon", sample_group as "group", beta, standard_error as "standardError", low, high, observations
           from web.convergence_estimate
           order by horizon_days, array_position(array['all', 'liquid', 'illiquid', 'low_spread', 'high_spread', 'stable', 'unstable'], sample_group)`,
        ),
        regressions: await query<StudyResults['regressions'][number]>(
          `select study, variable, coefficient, low, high, observations from web.regression_estimate order by study, variable`,
        ),
        portfolios: await query<StudyResults['portfolios'][number]>(
          `select horizon_days as "horizon", quintile, gross_return as "grossReturn", net_return as "netReturn"
           from web.portfolio_return order by horizon_days, quintile`,
        ),
        models: await query<StudyResults['models'][number]>(
          `select model_name as "name", out_of_sample_r2 as "outOfSampleR2", mean_absolute_error as "meanAbsoluteError"
           from web.model_comparison order by out_of_sample_r2`,
        ),
      };
    },
  };
}
