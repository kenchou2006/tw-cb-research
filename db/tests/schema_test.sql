-- 結構測試：在 migrations 全部套用後執行，全部包在交易內並回復，不留資料。
-- 用法：psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f db/tests/schema_test.sql
begin;

insert into core.data_source (source_id, name, publisher, license, attribution, public_display) values
  ('open',   '測試公開來源', '測試', 'test', 'test', true),
  ('closed', '測試授權來源', '測試', 'test', 'test', false);
insert into core.stock values ('T1', '測試股票', 'TWSE', null, 'open');
insert into core.bond (bond_code, name, stock_id, issue_date, maturity_date, issue_amount, is_secured, source_id) values
  ('A', '公開債', 'T1', '2026-01-02', '2029-01-02', 1000000, false, 'open'),
  ('B', '未授權債', 'T1', '2026-01-02', '2029-01-02', 1000000, false, 'open');
update core.bond set conversion_price_known_through = '2026-07-02';
insert into core.bond_balance values ('A', '2026-06-01', 750000, 'open');
insert into core.conversion_price values
  ('A', '2026-01-02', 50, null, 'issue', 'open'),
  ('A', '2026-07-01', 40, '2026-06-15', 'dividend', 'open'),
  ('B', '2026-01-02', 50, null, 'issue', 'open');
insert into core.stock_daily_price (stock_id, trade_date, close, volume, source_id) values
  ('T1', '2025-12-31', 60, 1, 'open'), ('T1', '2026-06-30', 60, 1, 'open'), ('T1', '2026-07-01', 60, 1, 'open'),
  ('T1', '2026-07-02', 60, 1, 'open'), ('T1', '2026-07-03', 60, 1, 'open');
insert into core.bond_daily_price (bond_code, trade_date, close, volume, source_id) values
  ('A', '2026-06-30', 126, 10, 'open'),
  ('A', '2026-07-01', 156, 10, 'open'),
  ('A', '2026-07-02', null, 0, 'open'),
  ('B', '2026-06-30', 126, 10, 'closed');
insert into core.model_run (kind, model_version, git_commit, is_published)
  values ('valuation', 'old', 'x', false), ('valuation', 'new', 'x', true);
insert into core.valuation (model_run_id, bond_code, trade_date, theoretical_price, stock_price, conversion_price, volatility, credit_spread, risk_free_rate)
  select model_run_id, 'A', '2026-06-30', case model_version when 'new' then 120 else 1 end, 60, 50, 0.3, 0.02, 0.015
  from core.model_run;

insert into core.model_run (kind, model_version, git_commit, is_published)
  values ('study', 'draft', 'x', false), ('study', 'final', 'x', true);
insert into core.convergence_estimate (model_run_id, horizon_days, sample_group, beta, standard_error, observations)
  select model_run_id, 20, 'all', case model_version when 'final' then -0.2 else 9 end, 0.05, 100
  from core.model_run where kind = 'study';

insert into core.put_schedule values ('A', '2026-07-01', 101, 'open');
insert into core.company_financial values ('T1', 2026, 1, '2026-05-15', 200, 80, null, null, 100, 12, 9, 'open');
insert into core.bond_event (bond_code, event_type, start_date, end_date, last_trading_date, last_conversion_date, redemption_price, source_id)
  values ('A', 'call', '2026-07-01', '2026-08-10', '2026-08-01', '2026-08-09', 100, 'open');
insert into core.valuation_scenario
  select model_run_id, 'A', '2026-06-30', 0, 0, 0, 120 from core.model_run where kind = 'valuation';

create function pg_temp.must_fail(stmt text, label text) returns void language plpgsql as $$
begin
  begin
    execute stmt;
  exception when integrity_constraint_violation then
    return;
  end;
  raise exception '應該被拒絕但成功了：%', label;
end $$;

do $$
declare m record;
begin
  -- 轉換價依生效日套用，不會提早
  select * into strict m from web.bond_daily_metric where bond_code = 'A' and trade_date = '2026-06-30';
  assert m.conversion_price = 50 and round(m.conversion_value, 6) = 120, '生效日前應使用舊轉換價';
  assert round(m.conversion_premium, 6) = 0.05, '溢價率';
  assert m.theoretical_price = 120 and round(m.deviation, 6) = 0.05, '只取已發布的模型版本';
  select * into strict m from web.bond_daily_metric where bond_code = 'A' and trade_date = '2026-07-01';
  assert m.conversion_price = 40 and round(m.conversion_value, 6) = 150, '生效日當天應使用新轉換價';

  -- 無成交日保留，但沒有市價、溢價率與偏誤
  select * into strict m from web.bond_daily_metric where bond_code = 'A' and trade_date = '2026-07-02';
  assert m.close is null and m.conversion_premium is null and m.deviation is null, '無成交日';

  -- 未獲授權的行情不會出現在網站 view
  assert not exists (select from web.bond_daily_metric where bond_code = 'B'
                     and (close is not null or volume is not null or conversion_premium is not null)), '未授權來源外洩';

  -- 沒有可轉債行情的日子仍有股價；超過轉換價紀錄範圍的日子不顯示轉換價與轉換價值
  select * into strict m from web.bond_daily_metric where bond_code = 'A' and trade_date = '2026-07-03';
  assert m.stock_close = 60 and m.volume is null and m.conversion_price is null and m.conversion_value is null, '沒有資料的日子';
  assert not exists (select from web.bond_daily_metric where trade_date < '2026-01-02'), '發行前的日子不應出現';
  assert m.stock_adjusted_close is null, '沒有還原係數時不應有還原股價';
  assert (select issue_conversion_price from web.bond where bond_code = 'A') = 50, '發行時轉換價';
  assert (select (stock_date, bond_date) = ('2026-07-03'::date, '2026-07-02'::date) from web.quote_date), '行情日期';
  assert (select count(*) from web.data_source) = 1, '未授權來源不應列出';

  -- 市場平均只計入有成交且有理論價的觀察值；研究結果只取已發布版本
  assert (select count(*) from web.market_deviation) = 1, '市場偏誤';
  assert (select round(median::numeric, 6) from web.market_deviation) = 0.05, '市場偏誤中位數';
  update core.valuation set call_condition_met = true;
  assert (select count(*) from web.market_deviation) = 0, '已達贖回條件的日子不列入市場平均';
  update core.valuation set call_condition_met = false;
  assert (select array_agg(beta) from web.convergence_estimate) = array[-0.2::double precision], '未發布的研究結果外洩';

  -- 賣回日 07-01 為第 0 天，06-30 為前一個交易日；沒有理論價的日子不計入
  assert (select array_agg(day_offset) from web.put_window) = array[-1], '賣回日位移';
  assert (select round(debt_ratio, 6) = 0.4 and current_ratio is null and round(operating_margin, 6) = 0.12
          from web.company_financial), '財務比率';
  assert (select current_assets is null and current_liabilities is null from web.company_financial), '沒有流動資產時應為空值';
  assert (select last_conversion_date = '2026-08-09' and redemption_price = 100 from web.bond_event where event_type = 'call'), '贖回公告';
  assert (select count(*) from web.valuation_scenario) = 1, '未發布的情境外洩';
  assert (select array_agg(model_version order by kind) from web.model_version) = array['final', 'new'], '模型版本';

  assert (select round(reduced_ratio, 6) from web.bond where bond_code = 'A') = 0.25, '已減少比例';
end $$;

select pg_temp.must_fail($q$insert into core.bond_daily_price (bond_code, trade_date, close, volume, source_id)
  values ('A', '2026-07-03', 100, 0, 'open')$q$, '無成交卻有收盤價');
select pg_temp.must_fail($q$insert into core.bond_event (bond_code, event_type, start_date, redemption_price, source_id)
  values ('A', 'put', '2026-07-01', 100, 'open')$q$, '贖回公告的欄位用在其他事件');
select pg_temp.must_fail($q$insert into core.model_run (kind, model_version, git_commit, is_published)
  values ('valuation', 'x', 'x', true)$q$, '同時發布兩個評價版本');
select pg_temp.must_fail($q$insert into core.model_run (kind, model_version, git_commit)
  values ('deviation', 'x', 'x')$q$, '機器學習模型沒有訓練截止日');

select pg_temp.must_fail($q$insert into core.convergence_estimate (model_run_id, horizon_days, sample_group, beta, standard_error, observations)
  select model_run_id, 20, 'all', 0, 1, 1 from core.model_run where kind = 'valuation' limit 1$q$, '收斂結果掛在評價模型下');

-- 只有 web 權限的帳號讀得到 view，讀不到 core
create role schema_test_reader;
grant usage on schema web to schema_test_reader;
grant select on all tables in schema web to schema_test_reader;
set local role schema_test_reader;
do $$
begin
  assert (select count(*) from web.bond_daily_metric where volume is not null) = 3, '網站帳號應可讀 view';
  begin
    perform 1 from core.bond_daily_price;
    raise exception '網站帳號不應能讀 core';
  exception when insufficient_privilege then null;
  end;
end $$;
reset role;

rollback;
\echo schema tests passed
