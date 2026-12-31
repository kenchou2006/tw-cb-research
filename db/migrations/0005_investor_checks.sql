-- 賣回兌現壓力與不行動的代價需要的欄位。需要先執行 0001 到 0004。

begin;

alter table core.bond_event
  add column last_trading_date date,
  add column last_conversion_date date,
  add column redemption_price numeric(10, 4) check (redemption_price > 0),
  add constraint bond_event_call_only check (
    event_type = 'call' or (last_trading_date is null and last_conversion_date is null and redemption_price is null)
  );
comment on table core.bond_event is
  '贖回（call）的 start_date 是公告日，end_date 是贖回日；最後交易日、最後轉換日與贖回價以公告為準，不知道時留空。';

create or replace view web.bond_event as
select e.event_id, e.bond_code, e.event_type, e.start_date, e.end_date, e.note,
       e.last_trading_date, e.last_conversion_date, e.redemption_price
from core.bond_event e
join core.data_source d on d.source_id = e.source_id and d.public_display
join web.bond b on b.bond_code = e.bond_code;

create or replace view web.company_financial as
select f.stock_id, f.fiscal_year, f.fiscal_quarter, f.published_date,
       f.total_liabilities / f.total_assets as debt_ratio,
       f.current_assets / nullif(f.current_liabilities, 0) as current_ratio,
       f.operating_income / nullif(f.revenue, 0) as operating_margin,
       f.net_income / nullif(f.revenue, 0) as net_margin,
       f.current_assets, f.current_liabilities
from core.company_financial f
join core.data_source d on d.source_id = f.source_id and d.public_display;

commit;
