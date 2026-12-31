-- 可轉債行情的均價、筆數與金額，分組利差，並讓網站的統計符合研究計畫的定義。需要先執行 0001 到 0007。
-- 取得可轉債行情之前還用不到，但越早執行越不會忘記。

begin;

-- 最後一筆成交可能遠早於股票收盤，所以另以均價重複檢驗；筆數用來設定最低成交門檻
alter table core.bond_daily_price
  add column average_price numeric(10, 4) check (average_price > 0),
  add column trade_count integer check (trade_count >= 0),
  add column amount numeric(16, 0) check (amount >= 0);
comment on column core.bond_daily_price.average_price is '等價成交均價，每 100 元面額；來源沒有時為 null';
comment on column core.bond_daily_price.amount is '成交金額（元）；來源沒有時為 null，分析時以張數與收盤價估計';

-- 沒有評等時要用高、中、低三組利差分別計算，同一檔同一天會有三個值
alter table core.credit_spread
  add column spread_set text not null default 'base' check (spread_set in ('base', 'low', 'high')),
  drop constraint credit_spread_pkey,
  add primary key (bond_code, spread_set, effective_date);
comment on column core.credit_spread.spread_set is 'base 是主要結果；low 與 high 是較低與較高的假設，分開評價';

-- 股價已達贖回條件、公司還沒公告贖回的日子，理論價等於轉換價值，不列入市場平均
create or replace view web.market_deviation as
select m.trade_date, avg(m.deviation) as average,
       percentile_cont(0.5) within group (order by m.deviation) as median, count(*) as bond_count
from web.bond_daily_metric m
where m.deviation is not null
  and not exists (
    select from core.valuation v
    join core.model_run r on r.model_run_id = v.model_run_id and r.is_published
    where v.bond_code = m.bond_code and v.trade_date = m.trade_date and v.call_condition_met
  )
group by m.trade_date;

-- 賣回日前後各 60 個交易日
create or replace view web.put_window as
with numbered as (
  select bond_code, trade_date, deviation,
         row_number() over (partition by bond_code order by trade_date) as day_number
  from web.bond_daily_metric
  where volume is not null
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
where n.deviation is not null and n.day_number - p.day_number between -60 and 60
group by n.day_number - p.day_number;

commit;
