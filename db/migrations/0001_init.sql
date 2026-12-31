-- 可轉債研究資料庫：初始結構（PostgreSQL 16 以上，部署目標為 Neon）
--
-- 兩個 schema：
--   core  pipeline 寫入的完整資料，可能含不得公開的來源
--   web   網站唯一能讀的 view，只放得出允許公開的資料
--
-- 單位：可轉債價格、轉換價值、理論價皆為「每 100 元面額」；金額為新臺幣元；
-- 比率為小數（0.05 = 5%）。日期一律是臺灣交易日或公告上的日期。

begin;

create schema core;
create schema web;

-- ---------------------------------------------------------------- 來源與批次

create table core.data_source (
  source_id       text primary key,
  name            text not null,
  publisher       text not null,
  url             text,
  license         text not null,
  attribution     text not null,
  -- 預設不可公開：確認授權後才改成 true
  public_display  boolean not null default false
);
comment on column core.data_source.public_display is
  '是否可在公開網站顯示原始值或衍生值。web schema 的 view 會依此過濾。';

create table core.ingest_run (
  ingest_run_id  bigint generated always as identity primary key,
  source_id      text not null references core.data_source,
  data_date      date,
  started_at     timestamptz not null default now(),
  finished_at    timestamptz,
  status         text not null default 'running'
                 check (status in ('running', 'succeeded', 'failed')),
  rows_read      integer check (rows_read >= 0),
  rows_rejected  integer check (rows_rejected >= 0),
  message        text,
  check ((status = 'running') = (finished_at is null))
);
create index on core.ingest_run (source_id, started_at desc);

-- ---------------------------------------------------------------- 主檔

create table core.stock (
  stock_id   text primary key,
  name       text not null,
  market     text not null check (market in ('TWSE', 'TPEX', 'EMERGING')),
  industry   text,
  source_id  text not null references core.data_source
);

-- 已到期或下櫃的債券要保留，避免存活者偏誤。
create table core.bond (
  bond_code                 text primary key,
  name                      text not null,
  stock_id                  text not null references core.stock,
  issue_date                date not null,
  maturity_date             date not null,
  -- 可轉換期間；停止轉換期間另記在 bond_event
  conversion_start_date     date,
  conversion_end_date       date,
  delisted_date             date,
  delist_reason             text check (delist_reason in ('matured', 'called', 'converted', 'put', 'other')),
  issue_amount              numeric(16, 0) not null check (issue_amount > 0),
  issue_price               numeric(10, 4) check (issue_price > 0),
  denomination              numeric(12, 0) not null default 100000 check (denomination > 0),
  coupon_rate               numeric(8, 6) not null default 0 check (coupon_rate >= 0),
  maturity_redemption_price numeric(10, 4) not null default 100 check (maturity_redemption_price > 0),
  is_secured                boolean not null,
  guarantor                 text,
  source_id                 text not null references core.data_source,
  check (maturity_date > issue_date),
  check (conversion_end_date >= conversion_start_date),
  check (delisted_date is null or delisted_date >= issue_date),
  check (delist_reason is null or delisted_date is not null)
);
create index on core.bond (stock_id);
create index on core.bond (maturity_date);

-- ---------------------------------------------------------------- 條款（依生效日保存歷史）

-- 每次重設一列。某日適用的轉換價 = effective_date <= 該日的最新一列。
create table core.conversion_price (
  bond_code       text not null references core.bond,
  effective_date  date not null,
  price           numeric(12, 4) not null check (price > 0),
  announced_date  date,
  reason          text not null
                  check (reason in ('issue', 'dividend', 'capital_change', 'reset', 'other')),
  source_id       text not null references core.data_source,
  primary key (bond_code, effective_date)
);
comment on column core.conversion_price.announced_date is
  '公告日。模型只能使用當時已公告的資訊，避免前視偏誤。';

create table core.put_schedule (
  bond_code  text not null references core.bond,
  put_date   date not null,
  put_price  numeric(10, 4) not null check (put_price > 0),
  source_id  text not null references core.data_source,
  primary key (bond_code, put_date)
);

-- 贖回條款，例如股價連續 30 個交易日達轉換價 130%。
create table core.call_term (
  bond_code         text not null references core.bond,
  start_date        date not null,
  end_date          date not null,
  kind              text not null check (kind in ('price_trigger', 'small_balance')),
  trigger_ratio     numeric(8, 4) not null check (trigger_ratio > 0),
  trigger_days      smallint check (trigger_days > 0),
  redemption_price  numeric(10, 4) not null default 100 check (redemption_price > 0),
  source_id         text not null references core.data_source,
  primary key (bond_code, kind, start_date),
  check (end_date >= start_date),
  check (kind <> 'price_trigger' or trigger_days is not null)
);
comment on column core.call_term.trigger_ratio is
  'price_trigger：股價／轉換價門檻（1.3）；small_balance：餘額／發行總額門檻（0.1）。';

create table core.bond_balance (
  bond_code           text not null references core.bond,
  as_of_date          date not null,
  outstanding_amount  numeric(16, 0) not null check (outstanding_amount >= 0),
  source_id           text not null references core.data_source,
  primary key (bond_code, as_of_date)
);

create table core.bond_event (
  event_id    bigint generated always as identity primary key,
  bond_code   text not null references core.bond,
  event_type  text not null check (event_type in
              ('listing', 'put', 'maturity', 'conversion_price_change', 'conversion_suspension', 'call', 'delisting')),
  start_date  date not null,
  end_date    date,
  note        text,
  source_id   text not null references core.data_source,
  check (end_date is null or end_date >= start_date),
  unique (bond_code, event_type, start_date)
);
create index on core.bond_event (start_date);

-- ---------------------------------------------------------------- 每日行情與市場輸入

-- 沒有成交的日子也要有一列：volume = 0 且 close 為 null。
-- 參考價另存，不得當成市價。
create table core.bond_daily_price (
  bond_code        text not null references core.bond,
  trade_date       date not null,
  open             numeric(10, 4) check (open > 0),
  high             numeric(10, 4) check (high > 0),
  low              numeric(10, 4) check (low > 0),
  close            numeric(10, 4) check (close > 0),
  reference_price  numeric(10, 4) check (reference_price > 0),
  volume           integer not null check (volume >= 0),
  source_id        text not null references core.data_source,
  primary key (bond_code, trade_date),
  check ((volume = 0) = (close is null)),
  check (high >= low)
);
create index on core.bond_daily_price (trade_date);
comment on column core.bond_daily_price.volume is '成交張數（每張面額 10 萬元）';

create table core.stock_daily_price (
  stock_id           text not null references core.stock,
  trade_date         date not null,
  open               numeric(12, 4) check (open > 0),
  high               numeric(12, 4) check (high > 0),
  low                numeric(12, 4) check (low > 0),
  close              numeric(12, 4) check (close > 0),
  volume             bigint not null check (volume >= 0),
  -- 還原係數：計算報酬與波動度用 close * adjustment_factor，計算轉換價值用 close
  adjustment_factor  numeric(16, 10) not null default 1 check (adjustment_factor > 0),
  source_id          text not null references core.data_source,
  primary key (stock_id, trade_date),
  check (high >= low)
);
create index on core.stock_daily_price (trade_date);

create table core.risk_free_rate (
  rate_date    date not null,
  tenor_years  numeric(6, 3) not null check (tenor_years > 0),
  rate         numeric(9, 6) not null,
  source_id    text not null references core.data_source,
  primary key (rate_date, tenor_years)
);

-- 財報。損益項目是當年度累計值。金融業沒有流動資產與流動負債。
create table core.company_financial (
  stock_id             text not null references core.stock,
  fiscal_year          smallint not null check (fiscal_year between 1990 and 2100),
  fiscal_quarter       smallint not null check (fiscal_quarter between 1 and 4),
  -- 公布日之後才能當成模型輸入
  published_date       date not null,
  total_assets         numeric(20, 0) not null check (total_assets > 0),
  total_liabilities    numeric(20, 0) not null check (total_liabilities >= 0),
  current_assets       numeric(20, 0) check (current_assets >= 0),
  current_liabilities  numeric(20, 0) check (current_liabilities >= 0),
  revenue              numeric(20, 0),
  operating_income     numeric(20, 0),
  net_income           numeric(20, 0),
  source_id            text not null references core.data_source,
  primary key (stock_id, fiscal_year, fiscal_quarter)
);

-- ---------------------------------------------------------------- 模型結果

create table core.model_run (
  model_run_id    bigint generated always as identity primary key,
  kind            text not null check (kind in ('valuation', 'deviation', 'study')),
  model_version   text not null,
  git_commit      text not null,
  parameters      jsonb not null default '{}',
  -- 訓練資料的最後一天；用來檢查有沒有用到未來資料
  train_end_date  date,
  created_at      timestamptz not null default now(),
  is_published    boolean not null default false,
  check (kind <> 'deviation' or train_end_date is not null),
  unique (model_run_id, kind)
);
-- 每種模型同時只有一個版本顯示在網站上
create unique index model_run_one_published on core.model_run (kind) where is_published;

create table core.valuation (
  model_run_id       bigint not null,
  kind               text not null default 'valuation' check (kind = 'valuation'),
  bond_code          text not null references core.bond,
  trade_date         date not null,
  theoretical_price  numeric(12, 4) not null check (theoretical_price > 0),
  delta              numeric(10, 6),
  -- 當天實際使用的輸入，讓結果可以重現
  stock_price        numeric(12, 4) not null check (stock_price > 0),
  conversion_price   numeric(12, 4) not null check (conversion_price > 0),
  volatility         numeric(9, 6) not null check (volatility > 0),
  credit_spread      numeric(9, 6) not null,
  risk_free_rate     numeric(9, 6) not null,
  primary key (model_run_id, bond_code, trade_date),
  foreign key (model_run_id, kind) references core.model_run (model_run_id, kind) on delete cascade
);
create index on core.valuation (bond_code, trade_date);
comment on column core.valuation.delta is
  '理論價對轉換價值的敏感度（0 到 1），不是對股價的敏感度。';

-- 情境試算：由評價程式事先算好，網站只查結果。三個變動量都是 0 的一列是基準。
create table core.valuation_scenario (
  model_run_id          bigint not null,
  bond_code             text not null,
  trade_date            date not null,
  stock_change          numeric(6, 4) not null check (stock_change > -1),
  volatility_change     numeric(6, 4) not null,
  credit_spread_change  numeric(6, 4) not null,
  theoretical_price     numeric(12, 4) not null check (theoretical_price > 0),
  primary key (model_run_id, bond_code, trade_date, stock_change, volatility_change, credit_spread_change),
  foreign key (model_run_id, bond_code, trade_date) references core.valuation on delete cascade
);

create table core.deviation_prediction (
  model_run_id         bigint not null,
  kind                 text not null default 'deviation' check (kind = 'deviation'),
  bond_code            text not null references core.bond,
  trade_date           date not null,
  base_value           numeric(12, 8) not null,
  predicted_deviation  numeric(12, 8) not null,
  primary key (model_run_id, bond_code, trade_date),
  foreign key (model_run_id, kind) references core.model_run (model_run_id, kind) on delete cascade
);
create index on core.deviation_prediction (bond_code, trade_date);

-- base_value + sum(shap_value) = predicted_deviation
create table core.deviation_contribution (
  model_run_id   bigint not null,
  bond_code      text not null,
  trade_date     date not null,
  feature        text not null,
  feature_value  double precision,
  shap_value     numeric(12, 8) not null,
  primary key (model_run_id, bond_code, trade_date, feature),
  foreign key (model_run_id, bond_code, trade_date)
    references core.deviation_prediction on delete cascade
);

-- 收斂檢定：未來 horizon_days 個交易日的偏誤變動對當日偏誤迴歸，beta < 0 表示收斂
create table core.convergence_estimate (
  model_run_id    bigint not null,
  kind            text not null default 'study' check (kind = 'study'),
  horizon_days    smallint not null check (horizon_days > 0),
  sample_group    text not null
                  check (sample_group in ('all', 'liquid', 'illiquid', 'low_spread', 'high_spread')),
  beta            double precision not null,
  standard_error  double precision not null check (standard_error > 0),
  observations    integer not null check (observations > 0),
  primary key (model_run_id, horizon_days, sample_group),
  foreign key (model_run_id, kind) references core.model_run (model_run_id, kind) on delete cascade
);

-- 每月依偏誤分五組的後續平均報酬；第 1 組偏誤最低
create table core.portfolio_return (
  model_run_id  bigint not null,
  kind          text not null default 'study' check (kind = 'study'),
  horizon_days  smallint not null check (horizon_days > 0),
  quintile      smallint not null check (quintile between 1 and 5),
  gross_return  double precision not null,
  net_return    double precision not null,
  primary key (model_run_id, horizon_days, quintile),
  foreign key (model_run_id, kind) references core.model_run (model_run_id, kind) on delete cascade,
  check (net_return <= gross_return)
);

-- 線性模型與機器學習模型的樣本外表現
create table core.model_comparison (
  model_run_id         bigint not null,
  kind                 text not null default 'study' check (kind = 'study'),
  model_name           text not null,
  out_of_sample_r2     double precision not null,
  mean_absolute_error  double precision not null check (mean_absolute_error >= 0),
  primary key (model_run_id, model_name),
  foreign key (model_run_id, kind) references core.model_run (model_run_id, kind) on delete cascade
);

-- ---------------------------------------------------------------- 網站用的 view
-- view 以擁有者權限讀 core，所以網站帳號只需要 web 的 select 權限。

create view web.data_source as
select source_id, name, publisher, url, license, attribution
from core.data_source
where public_display;

create view web.bond as
select b.bond_code, b.name, b.stock_id, s.name as stock_name, s.market, s.industry,
       b.issue_date, b.maturity_date, b.conversion_start_date, b.conversion_end_date, b.delisted_date, b.delist_reason,
       b.issue_amount, b.coupon_rate, b.maturity_redemption_price, b.is_secured, b.guarantor,
       bal.outstanding_amount, bal.as_of_date as balance_date,
       1 - bal.outstanding_amount / b.issue_amount as reduced_ratio,
       put.put_date as next_put_date, put.put_price as next_put_price
from core.bond b
join core.data_source bs on bs.source_id = b.source_id and bs.public_display
join core.stock s on s.stock_id = b.stock_id
join core.data_source ss on ss.source_id = s.source_id and ss.public_display
left join lateral (
  select x.outstanding_amount, x.as_of_date
  from core.bond_balance x
  join core.data_source d on d.source_id = x.source_id and d.public_display
  where x.bond_code = b.bond_code
  order by x.as_of_date desc limit 1
) bal on true
left join lateral (
  select x.put_date, x.put_price
  from core.put_schedule x
  join core.data_source d on d.source_id = x.source_id and d.public_display
  where x.bond_code = b.bond_code
    and x.put_date >= (now() at time zone 'Asia/Taipei')::date
  order by x.put_date limit 1
) put on true;
comment on column web.bond.reduced_ratio is
  '已減少比例（轉換、賣回、買回合計）。只有餘額時無法單獨算出已轉換比例。';

create view web.bond_event as
select e.event_id, e.bond_code, e.event_type, e.start_date, e.end_date, e.note
from core.bond_event e
join core.data_source d on d.source_id = e.source_id and d.public_display
join web.bond b on b.bond_code = e.bond_code;

create view web.conversion_price as
select c.bond_code, c.effective_date, c.price, c.reason
from core.conversion_price c
join core.data_source d on d.source_id = c.source_id and d.public_display
join web.bond b on b.bond_code = c.bond_code;

create view web.call_term as
select c.bond_code, c.kind, c.start_date, c.end_date, c.trigger_ratio, c.trigger_days, c.redemption_price
from core.call_term c
join core.data_source d on d.source_id = c.source_id and d.public_display
join web.bond b on b.bond_code = c.bond_code;

-- 每日指標。任何一項輸入的來源不可公開，整列就不出現，避免從衍生值反推。
create view web.bond_daily_metric as
select p.bond_code, p.trade_date, p.close, p.volume,
       sp.close as stock_close,
       sp.close * sp.adjustment_factor as stock_adjusted_close,
       cp.price as conversion_price,
       cv.conversion_value,
       p.close / cv.conversion_value - 1 as conversion_premium,
       v.theoretical_price, v.delta, v.volatility, v.credit_spread,
       (p.close - v.theoretical_price) / v.theoretical_price as deviation
from core.bond_daily_price p
join core.data_source pd on pd.source_id = p.source_id and pd.public_display
join web.bond b on b.bond_code = p.bond_code
join core.stock_daily_price sp on sp.stock_id = b.stock_id and sp.trade_date = p.trade_date
join core.data_source sd on sd.source_id = sp.source_id and sd.public_display
join lateral (
  select x.price, x.source_id
  from core.conversion_price x
  where x.bond_code = p.bond_code and x.effective_date <= p.trade_date
  order by x.effective_date desc limit 1
) cp on true
join core.data_source cd on cd.source_id = cp.source_id and cd.public_display
cross join lateral (select 100 / cp.price * sp.close as conversion_value) cv
left join (
  core.valuation v
  join core.model_run r on r.model_run_id = v.model_run_id and r.is_published
) on v.bond_code = p.bond_code and v.trade_date = p.trade_date;

create view web.deviation_contribution as
select c.bond_code, c.trade_date, c.feature, c.feature_value, c.shap_value,
       p.base_value, p.predicted_deviation
from core.deviation_contribution c
join core.deviation_prediction p using (model_run_id, bond_code, trade_date)
join core.model_run r on r.model_run_id = c.model_run_id and r.is_published
join web.bond_daily_metric m on m.bond_code = c.bond_code and m.trade_date = c.trade_date;

-- 全市場每日偏誤，只計入當日有成交且有理論價的債券
create view web.market_deviation as
select trade_date, avg(deviation) as average,
       percentile_cont(0.5) within group (order by deviation) as median, count(*) as bond_count
from web.bond_daily_metric
where deviation is not null
group by trade_date;

-- 賣回日前 60 至後 20 個交易日的偏誤。只納入已發生的賣回日；
-- 位移以該債券自己的每日資料列計算，無成交日也算一個交易日。
create view web.put_window as
with numbered as (
  select bond_code, trade_date, deviation,
         row_number() over (partition by bond_code order by trade_date) as day_number
  from web.bond_daily_metric
), put_day as (
  select s.bond_code, s.put_date, min(n.day_number) as day_number
  from core.put_schedule s
  join core.data_source d on d.source_id = s.source_id and d.public_display
  join numbered n on n.bond_code = s.bond_code and n.trade_date >= s.put_date
  group by s.bond_code, s.put_date
  having min(n.day_number) > 1
)
select (n.day_number - p.day_number)::integer as day_offset, avg(n.deviation) as average_deviation,
       avg(abs(n.deviation)) as average_absolute_deviation, count(*) as bond_count
from numbered n
join put_day p using (bond_code)
where n.deviation is not null and n.day_number - p.day_number between -60 and 20
group by n.day_number - p.day_number;

create view web.company_financial as
select f.stock_id, f.fiscal_year, f.fiscal_quarter, f.published_date,
       f.total_liabilities / f.total_assets as debt_ratio,
       f.current_assets / nullif(f.current_liabilities, 0) as current_ratio,
       f.operating_income / nullif(f.revenue, 0) as operating_margin,
       f.net_income / nullif(f.revenue, 0) as net_margin
from core.company_financial f
join core.data_source d on d.source_id = f.source_id and d.public_display;

create view web.valuation_scenario as
select s.bond_code, s.trade_date, s.stock_change, s.volatility_change, s.credit_spread_change, s.theoretical_price
from core.valuation_scenario s
join core.model_run r on r.model_run_id = s.model_run_id and r.is_published
join web.bond_daily_metric m on m.bond_code = s.bond_code and m.trade_date = s.trade_date;

create view web.model_version as
select kind, model_version, train_end_date, created_at
from core.model_run
where is_published;

create view web.factor_importance as
select feature, avg(abs(shap_value)) as mean_absolute_shap
from web.deviation_contribution
group by feature;

create view web.convergence_estimate as
select e.horizon_days, e.sample_group, e.beta, e.standard_error, e.observations
from core.convergence_estimate e
join core.model_run r on r.model_run_id = e.model_run_id and r.is_published;

create view web.portfolio_return as
select e.horizon_days, e.quintile, e.gross_return, e.net_return
from core.portfolio_return e
join core.model_run r on r.model_run_id = e.model_run_id and r.is_published;

create view web.model_comparison as
select e.model_name, e.out_of_sample_r2, e.mean_absolute_error
from core.model_comparison e
join core.model_run r on r.model_run_id = e.model_run_id and r.is_published;

commit;
