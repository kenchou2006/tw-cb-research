-- 還原股價、無風險利率與人工查證需要的資料表。需要先執行 0001 到 0005。

begin;

-- 除權息、現金增資等會讓股價跳空的事件。reference_price 是當天的開盤參考價。
create table core.stock_ex_date (
  stock_id            text not null references core.stock,
  ex_date             date not null,
  cash_dividend       numeric(14, 8) check (cash_dividend >= 0),
  -- 每股配發的股數：無償配股、現金增資
  stock_ratio         numeric(14, 8) check (stock_ratio >= 0),
  subscription_ratio  numeric(14, 8) check (subscription_ratio >= 0),
  subscription_price  numeric(12, 4) check (subscription_price >= 0),
  -- 來源直接公布的前一日收盤價與參考價；只有上櫃有
  previous_close      numeric(12, 4) check (previous_close > 0),
  reference_price     numeric(12, 4) check (reference_price > 0),
  source_id           text not null references core.data_source,
  primary key (stock_id, ex_date)
);
comment on table core.stock_ex_date is
  '金額為 null 表示來源還沒公布；過了除權息日仍是 null 時，之前的股價無法還原。減資與面額變更不在來源裡。';

-- 處置股票的期間，用來檢查排除後結果是否改變。
create table core.stock_alert (
  stock_id    text not null references core.stock,
  start_date  date not null,
  end_date    date not null,
  note        text,
  source_id   text not null references core.data_source,
  primary key (stock_id, start_date),
  check (end_date >= start_date)
);

-- 發行公司與可轉債有關的重大訊息。只當線索，要人工查證後才寫進轉換價或贖回公告。
create table core.bond_news (
  stock_id      text not null references core.stock,
  announced_at  timestamp not null,
  subject       text not null,
  detail        text not null,
  source_id     text not null references core.data_source,
  primary key (stock_id, announced_at, subject)
);
comment on column core.bond_news.announced_at is '發言日期與時間（臺灣時間）';

comment on column core.risk_free_rate.rate_date is
  '最早可以使用這個利率的日期，不是利率所屬的月份，避免用到當時還沒公布的數字。';

-- 股價已連續達到贖回門檻、但公司還沒公告贖回的日子。這時理論價等於轉換價值，主分析要排除。
alter table core.valuation add column call_condition_met boolean;
comment on column core.valuation.call_condition_met is 'null 表示這筆結果是在新增此欄位之前算的';

grant select, insert, update on core.stock_alert, core.bond_news, core.risk_free_rate to open_data_loader;
-- 預告取消或改期時要刪除
grant select, insert, update, delete on core.stock_ex_date to open_data_loader;
grant select on core.stock_ex_date, core.stock_alert, core.bond_news to valuation_writer;

commit;
