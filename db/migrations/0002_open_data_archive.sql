-- 只提供最新一期的政府開放資料，每天保存一份累積成歷史。
-- 與 0001 的 core、web 互相獨立：這裡是來源原文，之後再由 pipeline 整理進 core。

begin;

create schema archive;

create table archive.open_data_snapshot (
  snapshot_id     bigint generated always as identity primary key,
  dataset         text not null,
  data_date       date not null,
  -- 同一資料日期的第幾版；來源更正時新增一列，不覆蓋舊版
  revision        smallint not null check (revision > 0),
  fetched_at      timestamptz not null,
  row_count       integer not null check (row_count > 0),
  content_sha256  text not null,
  url             text not null,
  -- json 會保留來源原文；pglz 的壓縮結果比 lz4 小
  body            json compression pglz not null,
  unique (dataset, data_date, revision)
);
comment on column archive.open_data_snapshot.data_date is '來源標示的資料日期或出表日期';
comment on column archive.open_data_snapshot.fetched_at is
  '抓取時間。模型只能使用當時已抓到的版本，避免前視偏誤。';

-- 每日工作專用帳號：只能讀取和新增，不能修改或刪除歷史。
-- 密碼隨機產生，不寫進存放庫；從 Neon 主控台的 Connect 取得連線字串，也可以在那裡重設。
do $$ begin
  if not exists (select from pg_roles where rolname = 'open_data_writer') then
    execute format('create role open_data_writer login password %L',
                   gen_random_uuid()::text || gen_random_uuid()::text);
  end if;
end $$;
grant usage on schema archive to open_data_writer;
grant select, insert on archive.open_data_snapshot to open_data_writer;

commit;
