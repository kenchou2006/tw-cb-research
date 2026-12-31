-- 研究結果：信賴區間、依穩定程度分組的收斂，與各項迴歸係數。需要先執行 0001 到 0006。

begin;

-- 觀察期間重疊時，信賴區間要用 t 分布與修正後的標準誤，不能由 1.96 倍標準誤推回來。
alter table core.convergence_estimate
  add column low double precision,
  add column high double precision,
  add constraint convergence_interval check (low <= beta and beta <= high),
  drop constraint convergence_estimate_sample_group_check,
  add constraint convergence_estimate_sample_group_check check (sample_group in
    ('all', 'liquid', 'illiquid', 'low_spread', 'high_spread', 'stable', 'unstable'));

-- 影響因素、穩健性檢驗、股債參與程度等迴歸的每個係數
create table core.regression_estimate (
  model_run_id    bigint not null,
  kind            text not null default 'study' check (kind = 'study'),
  study           text not null,
  variable        text not null,
  coefficient     double precision not null,
  standard_error  double precision not null check (standard_error > 0),
  low             double precision not null,
  high            double precision not null,
  observations    integer not null check (observations > 0),
  primary key (model_run_id, study, variable),
  foreign key (model_run_id, kind) references core.model_run (model_run_id, kind) on delete cascade,
  check (low <= coefficient and coefficient <= high)
);

create or replace view web.convergence_estimate as
select e.horizon_days, e.sample_group, e.beta, e.standard_error, e.observations, e.low, e.high
from core.convergence_estimate e
join core.model_run r on r.model_run_id = e.model_run_id and r.is_published;

create view web.regression_estimate as
select e.study, e.variable, e.coefficient, e.standard_error, e.low, e.high, e.observations
from core.regression_estimate e
join core.model_run r on r.model_run_id = e.model_run_id and r.is_published;
grant select on web.regression_estimate to web_reader;

-- 研究程式與評價程式共用帳號：只能寫結果，不能改輸入，也不能發布版本
grant insert (train_end_date) on core.model_run to valuation_writer;
grant insert, update, delete on core.deviation_prediction, core.deviation_contribution, core.convergence_estimate,
  core.portfolio_return, core.model_comparison, core.regression_estimate to valuation_writer;

commit;
