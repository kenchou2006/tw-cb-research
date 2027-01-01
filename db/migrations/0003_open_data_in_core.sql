-- 讓 core 能放政府開放資料，並在缺少資料時留空，不用預設值代替。
-- 需要先執行 0001 與 0002。

begin;

-- 開放資料沒有到期贖回價。原本的預設值 100 會把「不知道」寫成 100。
alter table core.bond
  alter column maturity_redemption_price drop not null,
  alter column maturity_redemption_price drop default,
  add column conversion_price_known_through date;
comment on column core.bond.conversion_price_known_through is
  '轉換價調整紀錄完整到哪一天。之後的日子不知道有沒有調整過，網站不顯示轉換價與轉換價值。null 表示完全沒有紀錄。';

-- 來源有時只列賣回日，沒有賣回價。
alter table core.put_schedule alter column put_price drop not null;

-- null 表示沒有除權息資料，不能算還原股價。
alter table core.stock_daily_price
  alter column adjustment_factor drop not null,
  alter column adjustment_factor drop default;

comment on column core.company_financial.published_date is
  '最早可以使用這份數字的日期：公布日；不知道公布日時，用第一次抓到這些數字的日期。';

alter table core.ingest_run
  add column snapshot_id bigint references archive.open_data_snapshot;
comment on column core.ingest_run.snapshot_id is '這次處理的是哪一份存檔；不是來自存檔時為 null';
create index on core.ingest_run (snapshot_id);

-- ---------------------------------------------------------------- view

create or replace view web.bond as
select b.bond_code, b.name, b.stock_id, s.name as stock_name, s.market, s.industry,
       b.issue_date, b.maturity_date, b.conversion_start_date, b.conversion_end_date, b.delisted_date, b.delist_reason,
       b.issue_amount, b.coupon_rate, b.maturity_redemption_price, b.is_secured, b.guarantor,
       bal.outstanding_amount, bal.as_of_date as balance_date,
       1 - bal.outstanding_amount / b.issue_amount as reduced_ratio,
       put.put_date as next_put_date, put.put_price as next_put_price,
       issue_price.price as issue_conversion_price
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
) put on true
left join lateral (
  select x.price
  from core.conversion_price x
  join core.data_source d on d.source_id = x.source_id and d.public_display
  where x.bond_code = b.bond_code and x.reason = 'issue'
  order by x.effective_date limit 1
) issue_price on true;
comment on column web.bond.issue_conversion_price is
  '發行時的轉換價。除權息等調整後會改變，不能當成目前的轉換價。';

-- 每日指標：流通期間內，標的股票每個交易日一列。
-- 沒有可轉債行情（或來源不可公開）時 volume 為 null，與「當日無成交」的 0 不同。
-- 任何衍生值的輸入不可公開，該衍生值就是 null，避免反推。
create or replace view web.bond_daily_metric as
select b.bond_code, sp.trade_date, p.close, p.volume,
       sp.close as stock_close,
       sp.close * sp.adjustment_factor as stock_adjusted_close,
       cp.price as conversion_price,
       cv.conversion_value,
       p.close / cv.conversion_value - 1 as conversion_premium,
       v.theoretical_price, v.delta, v.volatility, v.credit_spread,
       (p.close - v.theoretical_price) / v.theoretical_price as deviation
from core.bond b
join core.data_source bs on bs.source_id = b.source_id and bs.public_display
join core.stock s on s.stock_id = b.stock_id
join core.data_source ss on ss.source_id = s.source_id and ss.public_display
join core.stock_daily_price sp on sp.stock_id = b.stock_id
  and sp.trade_date >= b.issue_date and (b.delisted_date is null or sp.trade_date < b.delisted_date)
join core.data_source sd on sd.source_id = sp.source_id and sd.public_display
left join (
  core.bond_daily_price p
  join core.data_source pd on pd.source_id = p.source_id and pd.public_display
) on p.bond_code = b.bond_code and p.trade_date = sp.trade_date
left join lateral (
  select x.price, d.public_display
  from core.conversion_price x
  join core.data_source d on d.source_id = x.source_id
  where x.bond_code = b.bond_code and x.effective_date <= sp.trade_date
  order by x.effective_date desc limit 1
) cp on cp.public_display and sp.trade_date <= b.conversion_price_known_through
cross join lateral (select 100 / cp.price * sp.close as conversion_value) cv
left join (
  core.valuation v
  join core.model_run r on r.model_run_id = v.model_run_id and r.is_published
) on v.bond_code = b.bond_code and v.trade_date = sp.trade_date and cp.price is not null;

-- 偏誤模型用到可轉債市價，所以市價不可公開時也不顯示
create or replace view web.deviation_contribution as
select c.bond_code, c.trade_date, c.feature, c.feature_value, c.shap_value,
       p.base_value, p.predicted_deviation
from core.deviation_contribution c
join core.deviation_prediction p using (model_run_id, bond_code, trade_date)
join core.model_run r on r.model_run_id = c.model_run_id and r.is_published
join web.bond_daily_metric m on m.bond_code = c.bond_code and m.trade_date = c.trade_date
where m.volume is not null;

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
where n.deviation is not null and n.day_number - p.day_number between -60 and 20
group by n.day_number - p.day_number;

create or replace view web.valuation_scenario as
select s.bond_code, s.trade_date, s.stock_change, s.volatility_change, s.credit_spread_change, s.theoretical_price
from core.valuation_scenario s
join core.model_run r on r.model_run_id = s.model_run_id and r.is_published
join web.bond_daily_metric m on m.bond_code = s.bond_code and m.trade_date = s.trade_date
where m.theoretical_price is not null;

-- 股票與可轉債行情各到哪一天；沒有可公開的行情時為 null
create view web.quote_date as
select (select max(p.trade_date) from core.stock_daily_price p
        join core.data_source d on d.source_id = p.source_id and d.public_display) as stock_date,
       (select max(p.trade_date) from core.bond_daily_price p
        join core.data_source d on d.source_id = p.source_id and d.public_display) as bond_date;

-- 每個公開來源已匯入到哪一天
create view web.data_status as
select r.source_id, max(r.data_date) as data_date
from core.ingest_run r
join core.data_source d on d.source_id = r.source_id and d.public_display
where r.status = 'succeeded'
group by r.source_id;

-- ---------------------------------------------------------------- 帳號
-- 密碼隨機產生，不寫進存放庫；從 Neon 主控台的 Connect 取得連線字串。

do $$
declare role_name text;
begin
  foreach role_name in array array['open_data_loader', 'web_reader'] loop
    if not exists (select from pg_roles where rolname = role_name) then
      execute format('create role %I login password %L', role_name,
                     gen_random_uuid()::text || gen_random_uuid()::text);
    end if;
  end loop;
end $$;

-- 轉換程式：讀存檔、寫 core，不能改存檔
grant usage on schema archive, core to open_data_loader;
grant select on archive.open_data_snapshot to open_data_loader;
grant select, insert, update on core.data_source, core.ingest_run, core.stock, core.bond, core.conversion_price,
  core.bond_balance, core.stock_daily_price, core.company_financial to open_data_loader;
grant select, insert, update, delete on core.put_schedule, core.bond_event to open_data_loader;

-- 網站：只能讀 web
grant usage on schema web to web_reader;
grant select on all tables in schema web to web_reader;
alter default privileges in schema web grant select on tables to web_reader;

commit;
