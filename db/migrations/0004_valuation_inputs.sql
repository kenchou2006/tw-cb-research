-- 評價程式需要的輸入、無法評價的原因，以及寫入帳號。需要先執行 0001 到 0003。

begin;

-- 沒有贖回條款（確定沒有）與不知道有沒有，評價結果差很多，所以分開記錄。
alter table core.bond add column call_terms_known boolean not null default false;
comment on column core.bond.call_terms_known is
  'core.call_term 是否已完整。false 表示還不知道有沒有贖回條款，不可評價。';

comment on column core.risk_free_rate.rate is '年複利殖利率，小數（0.015 = 1.5%）';

-- 某日適用的利差 = effective_date <= 該日的最新一列。有無擔保會影響利差，所以依債券而不是公司記錄。
create table core.credit_spread (
  bond_code       text not null references core.bond,
  -- 當時已經可以得知的日期，例如評等公布日，避免用到未來資訊
  effective_date  date not null,
  spread          numeric(9, 6) not null check (spread >= 0 and spread < 1),
  method          text not null,
  source_id       text not null references core.data_source,
  primary key (bond_code, effective_date)
);
comment on column core.credit_spread.spread is '連續複利的信用利差，小數（0.02 = 2 個百分點）';

-- 有股價但沒有評價的日子，與原因。補齊資料並評價後會刪除。
create table core.valuation_skip (
  model_run_id  bigint not null references core.model_run on delete cascade,
  bond_code     text not null references core.bond,
  trade_date    date not null,
  reason        text not null,
  primary key (model_run_id, bond_code, trade_date)
);

do $$
begin
  if not exists (select from pg_roles where rolname = 'valuation_writer') then
    execute format('create role valuation_writer login password %L',
                   gen_random_uuid()::text || gen_random_uuid()::text);
  end if;
end $$;

-- 評價程式：讀 core，只寫評價結果，不能改輸入，也不能發布模型版本
grant usage on schema core to valuation_writer;
grant select on all tables in schema core to valuation_writer;
grant insert (kind, model_version, git_commit, parameters) on core.model_run to valuation_writer;
grant insert, update, delete on core.valuation, core.valuation_scenario to valuation_writer;
grant insert, update, delete on core.valuation_skip to valuation_writer;

commit;
