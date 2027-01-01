"""讀取 core 的條款、股價與利率，計算理論價與情境結果並寫回 core。

用法：DATABASE_URL=... python pipeline/value_bonds.py [--start 日期] [--end 日期] [--volatility-days 天數] [--model ayache] [--recompute]

缺少任何輸入時不評價，也不用預設值代替，只在 core.valuation_skip 記下原因。
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import os
import subprocess
import sys
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta

import psycopg
from psycopg.rows import dict_row

import formula
from cb_pricing import DefaultModel
from cb_pricing.daily import VOLATILITY_DAYS, CallTerm, StockDay, Terms, scenarios, value_day

# 計算方法改變、結果會不同時要更新，新結果才不會混進舊版本
MODEL_VERSION = "tf-1"
SECOND_VERSION = "afv-1"
STOCK_CHANGES = (-0.2, -0.1, 0.0, 0.1, 0.2)
VOLATILITY_CHANGES = (-0.05, 0.0, 0.05)
SPREAD_CHANGES = (-0.01, 0.0, 0.01)
# 利率超過這個天數沒有更新就不使用。中央銀行每月公布一次，公布日可能前後差幾週
MAX_RATE_AGE = timedelta(days=62)
# 每批計算與寫入的筆數
BATCH = 400


def parameters(volatility_days: int, volatility_lag: int = 0, spread_set: str = "base", model: DefaultModel | None = None) -> dict:
    """影響結果的設定；設定不同就是不同的 model_run，結果不會混在一起。"""
    lag = {"volatility_lag": volatility_lag} if volatility_lag else {}
    spread = {"spread_set": spread_set} if spread_set != "base" else {}
    return lag | spread | formula.parameters(model) | {
        "volatility_days": volatility_days,
        "ignored_terms": ["small_balance", "conversion_suspension"],
    }


class Missing(ValueError):
    """缺少評價需要的資料。"""


@dataclass(frozen=True)
class Job:
    bond_code: str
    day: date
    terms: Terms
    history: list[StockDay]
    risk_free_rate: float
    credit_spread: float
    volatility_days: int
    with_scenarios: bool
    volatility_lag: int = 0
    # None 是主要公式
    model: DefaultModel | None = None


@dataclass(frozen=True)
class Result:
    bond_code: str
    day: date
    row: dict | None = None
    scenarios: tuple = ()
    reason: str | None = None
    failed: bool = False


def group(conn, query: str, values: tuple = ()) -> dict[str, list[dict]]:
    """把查詢結果依第一欄分組。"""
    groups = defaultdict(list)
    for row in conn.execute(query, values or None):
        groups[next(iter(row.values()))].append(row)
    return groups


class Inputs:
    """一次讀入所有輸入；每個方法只回傳指定日期當時已經知道的內容。"""

    def __init__(
        self,
        conn,
        start: date,
        end: date,
        volatility_days: int = VOLATILITY_DAYS,
        volatility_lag: int = 0,
        spread_set: str = "base",
        model: DefaultModel | None = None,
    ):
        self.model = model
        self.volatility_days, self.volatility_lag = volatility_days, volatility_lag
        self.bonds = conn.execute("select * from core.bond order by bond_code").fetchall()
        self.conversion_prices = group(conn, "select * from core.conversion_price order by bond_code, effective_date")
        self.puts = group(conn, "select * from core.put_schedule order by bond_code, put_date")
        self.calls = group(conn, "select * from core.call_term where kind = 'price_trigger'")
        self.called = group(conn, "select bond_code, start_date from core.bond_event where event_type = 'call'")
        self.spreads = group(
            conn, "select * from core.credit_spread where spread_set = %s order by bond_code, effective_date", (spread_set,)
        )
        self.rates = group(conn, "select * from core.risk_free_rate order by rate_date, tenor_years")
        self.rate_dates = sorted(self.rates)
        calendar = conn.execute(
            "select distinct trade_date from core.stock_daily_price where trade_date <= %s order by trade_date", (end,)
        )
        self.calendar = [row["trade_date"] for row in calendar]
        first = max(0, bisect_left(self.calendar, start) - volatility_days - volatility_lag)
        self.stocks = defaultdict(dict)
        if self.calendar:
            for row in conn.execute(
                """select stock_id, trade_date, close, adjustment_factor from core.stock_daily_price
                   where trade_date between %s and %s and stock_id in (select stock_id from core.bond)""",
                (self.calendar[first:][0] if first < len(self.calendar) else start, end),
            ):
                self.stocks[row["stock_id"]][row["trade_date"]] = row

    def days(self, bond: dict, start: date, end: date) -> list[date]:
        """流通期間內，標的股票有資料的交易日。"""
        return sorted(
            day
            for day in self.stocks[bond["stock_id"]]
            if start <= day <= end
            and bond["issue_date"] <= day < bond["maturity_date"]
            and (bond["delisted_date"] is None or day < bond["delisted_date"])
        )

    def terms(self, bond: dict, day: date) -> Terms:
        code = bond["bond_code"]
        if any(event["start_date"] <= day for event in self.called[code]):
            raise Missing("已進入贖回程序")
        if bond["coupon_rate"]:
            raise Missing("尚不支援有票息的債券")
        if bond["maturity_redemption_price"] is None:
            raise Missing("沒有到期贖回價")
        if bond["conversion_start_date"] is None or bond["conversion_end_date"] is None:
            raise Missing("沒有轉換期間")
        prices = [row for row in self.conversion_prices[code] if row["effective_date"] <= day]
        known = bond["conversion_price_known_through"]
        if not prices or known is None or day > known:
            raise Missing("不確定當天適用的轉換價")
        puts = [row for row in self.puts[code] if row["put_date"] >= day]
        if any(row["put_price"] is None for row in puts):
            raise Missing("沒有賣回價")
        calls = self.calls[code]
        if not bond["call_terms_known"]:
            raise Missing("不知道贖回條款")
        if len(calls) > 1:
            raise Missing("尚不支援多段贖回條款")
        call = None
        if calls:
            (row,) = calls
            call = CallTerm(
                row["start_date"],
                min(row["end_date"], bond["maturity_date"]),
                float(row["trigger_ratio"]),
                row["trigger_days"],
                float(row["redemption_price"]),
            )
        return Terms(
            maturity=bond["maturity_date"],
            conversion_prices=tuple((row["effective_date"], float(row["price"])) for row in prices),
            conversion_start=bond["conversion_start_date"],
            conversion_end=bond["conversion_end_date"],
            puts=tuple((row["put_date"], float(row["put_price"])) for row in puts),
            call=call,
            redemption=float(bond["maturity_redemption_price"]),
        )

    def history(self, stock_id: str, day: date) -> list[StockDay]:
        """波動度需要的股價。交易日曆取自所有股票，這檔沒有資料的日子視為無成交。"""
        last = bisect_right(self.calendar, day)
        window = self.calendar[max(0, last - self.volatility_days - self.volatility_lag - 1) : last]
        rows = self.stocks[stock_id]
        result = []
        for trade_date in window:
            row = rows.get(trade_date)
            if row is None or row["close"] is None:
                result.append(StockDay(trade_date, None))
            elif row["adjustment_factor"] is None:
                raise Missing("沒有除權息資料，無法還原股價")
            else:
                result.append(StockDay(trade_date, float(row["close"]), float(row["adjustment_factor"])))
        return result

    def risk_free_rate(self, day: date, years: float) -> float:
        """依剩餘年限線性內插公債殖利率，並換算為連續複利。"""
        index = bisect_right(self.rate_dates, day)
        if not index or day - self.rate_dates[index - 1] > MAX_RATE_AGE:
            raise Missing("沒有近期的無風險利率")
        curve = [(float(r["tenor_years"]), float(r["rate"])) for r in self.rates[self.rate_dates[index - 1]]]
        (tenor, rate), *rest = curve
        for next_tenor, next_rate in rest:
            if years <= tenor:
                break
            if years < next_tenor:
                rate += (next_rate - rate) * (years - tenor) / (next_tenor - tenor)
                break
            tenor, rate = next_tenor, next_rate
        return math.log1p(rate)

    def credit_spread(self, code: str, day: date) -> float:
        known = [row for row in self.spreads[code] if row["effective_date"] <= day]
        if not known:
            raise Missing("沒有信用利差")
        return float(known[-1]["spread"])

    def job(self, bond: dict, day: date, with_scenarios: bool) -> Job:
        code = bond["bond_code"]
        terms = self.terms(bond, day)
        history = self.history(bond["stock_id"], day)
        rate = self.risk_free_rate(day, (bond["maturity_date"] - day).days / 365)
        spread = self.credit_spread(code, day)
        return Job(code, day, terms, history, rate, spread, self.volatility_days, with_scenarios, self.volatility_lag, self.model)

    def ends_month(self, day: date) -> bool:
        """已知的交易日中，是不是當月最後一個。"""
        index = bisect_right(self.calendar, day)
        return index == len(self.calendar) or self.calendar[index].month != day.month


def value(job: Job) -> Result:
    try:
        found = value_day(
            job.terms,
            job.history,
            job.day,
            risk_free_rate=job.risk_free_rate,
            credit_spread=job.credit_spread,
            volatility_days=job.volatility_days,
            volatility_lag=job.volatility_lag,
            model=job.model,
        )
        grid = ()
        if job.with_scenarios:
            grid = tuple(scenarios(found, STOCK_CHANGES, VOLATILITY_CHANGES, SPREAD_CHANGES, model=job.model).items())
    except ValueError as error:
        return Result(job.bond_code, job.day, reason=str(error))
    except Exception as error:  # 單一債券出錯時，其他債券仍要算完
        return Result(job.bond_code, job.day, reason=f"計算錯誤 {type(error).__name__}", failed=True)
    row = {
        "price": found.theoretical_price,
        "delta": found.delta,
        "stock_price": found.stock_price,
        "conversion_price": found.conversion_price,
        "volatility": found.volatility,
        "credit_spread": found.credit_spread,
        "risk_free_rate": found.risk_free_rate,
        "call_condition_met": job.terms.call is not None and found.days_met >= job.terms.call.trigger_days,
    }
    return Result(job.bond_code, job.day, row, grid)


def model_run_id(
    conn,
    commit: str,
    volatility_days: int = VOLATILITY_DAYS,
    volatility_lag: int = 0,
    spread_set: str = "base",
    model: DefaultModel | None = None,
) -> int:
    """同一版本與參數共用一筆 model_run，每天的新結果會接在後面。"""
    version = SECOND_VERSION if model else MODEL_VERSION
    key = ("valuation", version, json.dumps(parameters(volatility_days, volatility_lag, spread_set, model)))
    found = conn.execute(
        """select model_run_id from core.model_run
           where kind = %s and model_version = %s and parameters = %s::jsonb order by 1 limit 1""",
        key,
    ).fetchone()
    if found is None:
        found = conn.execute(
            """insert into core.model_run (kind, model_version, parameters, git_commit)
               values (%s, %s, %s::jsonb, %s) returning model_run_id""",
            (*key, commit),
        ).fetchone()
    return found["model_run_id"]


def save(conn, run_id: int, results: Sequence[Result]) -> None:
    """整批一個交易：理論價、情境與原因互相一致。"""
    keys = [(run_id, r.bond_code, r.day) for r in results]
    where = "where model_run_id = %s and bond_code = %s and trade_date = %s"
    with conn.transaction(), conn.cursor() as cursor:
        # 情境結果會跟著 valuation 一起刪除
        cursor.executemany(f"delete from core.valuation {where}", keys)
        cursor.executemany(f"delete from core.valuation_skip {where}", keys)
        cursor.executemany(
            "insert into core.valuation_skip (model_run_id, bond_code, trade_date, reason) values (%s, %s, %s, %s)",
            [(run_id, r.bond_code, r.day, r.reason) for r in results if r.row is None],
        )
        cursor.executemany(
            """insert into core.valuation (model_run_id, bond_code, trade_date, theoretical_price, delta, stock_price,
                 conversion_price, volatility, credit_spread, risk_free_rate, call_condition_met)
               values (%(run)s, %(bond)s, %(day)s, %(price)s, %(delta)s, %(stock_price)s, %(conversion_price)s,
                 %(volatility)s, %(credit_spread)s, %(risk_free_rate)s, %(call_condition_met)s)""",
            [{"run": run_id, "bond": r.bond_code, "day": r.day, **r.row} for r in results if r.row],
        )
        cursor.executemany(
            """insert into core.valuation_scenario (model_run_id, bond_code, trade_date, stock_change,
                 volatility_change, credit_spread_change, theoretical_price)
               values (%s, %s, %s, %s, %s, %s, %s)""",
            [(run_id, r.bond_code, r.day, *changes, price) for r in results for changes, price in r.scenarios],
        )


def pending(inputs: Inputs, start: date, end: date, done: set) -> Iterator[Job | Result]:
    """還沒有結果的每檔每天；缺資料的直接給出原因。"""
    for bond in inputs.bonds:
        code, days = bond["bond_code"], inputs.days(bond, start, end)
        for day in days:
            if (code, day) in done:
                continue
            try:
                with_scenarios = not inputs.volatility_lag and (day == days[-1] or inputs.ends_month(day))
                yield inputs.job(bond, day, with_scenarios)
            except Missing as error:
                yield Result(code, day, reason=str(error))


def prune_scenarios(conn, run_id: int) -> None:
    """只留每檔最新一天（網站用）與每月最後一個交易日、股價不變的 9 種組合（研究用）。

    每檔每天有 45 筆，全部保留的話，一年會超過免費資料庫的容量。
    """
    conn.execute(
        """with month_end as (
             select max(trade_date) as day from core.stock_daily_price group by date_trunc('month', trade_date)
           ), latest as (
             select bond_code, max(trade_date) as day from core.valuation_scenario where model_run_id = %(run)s group by 1
           )
           delete from core.valuation_scenario s using latest
           where s.model_run_id = %(run)s and latest.bond_code = s.bond_code and s.trade_date < latest.day
             and (s.stock_change <> 0 or s.trade_date not in (select day from month_end))""",
        {"run": run_id},
    )


def run(
    conn,
    start: date,
    end: date,
    *,
    commit: str,
    workers: int | None = None,
    recompute: bool = False,
    volatility_days: int = VOLATILITY_DAYS,
    volatility_lag: int = 0,
    spread_set: str = "base",
    model: DefaultModel | None = None,
) -> bool:
    """評價 start 到 end 的每個交易日；情境只算每檔的最後一天與每月最後一個交易日。回傳是否沒有計算錯誤。

    分批計算與寫入，中斷後重新執行會從還沒有結果的地方接續。
    """
    conn.row_factory = dict_row
    pool = None if workers == 1 else ProcessPoolExecutor(workers)
    try:
        inputs = Inputs(conn, start, end, volatility_days, volatility_lag, spread_set, model)
        run_id = model_run_id(conn, commit, volatility_days, volatility_lag, spread_set, model)
        rows = conn.execute("select bond_code, trade_date from core.valuation where model_run_id = %s", (run_id,))
        done = set() if recompute else {(row["bond_code"], row["trade_date"]) for row in rows}
        valued, reasons, failed = 0, Counter(), False
        for batch in itertools.batched(pending(inputs, start, end, done), BATCH, strict=False):
            jobs = [item for item in batch if isinstance(item, Job)]
            results = [item for item in batch if isinstance(item, Result)]
            results += pool.map(value, jobs, chunksize=4) if pool else map(value, jobs)
            save(conn, run_id, results)
            valued += sum(result.row is not None for result in results)
            reasons.update(result.reason for result in results if result.reason)
            failed |= any(result.failed for result in results)
        prune_scenarios(conn, run_id)
        print(f"完成 {valued} 筆理論價，{reasons.total()} 筆未評價", flush=True)
        for reason, count in reasons.most_common():
            print(f"  {reason}：{count} 筆", flush=True)
        return not failed
    finally:
        conn.row_factory = psycopg.rows.tuple_row
        if pool:
            pool.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description="計算可轉債理論價並寫入 core")
    parser.add_argument("--start", type=date.fromisoformat, help="預設為最新的交易日")
    parser.add_argument("--end", type=date.fromisoformat, help="預設為最新的交易日")
    parser.add_argument("--recompute", action="store_true", help="輸入資料更正後，重算已有的結果")
    parser.add_argument(
        "--volatility-days",
        type=int,
        choices=(60, 120, 250),
        default=VOLATILITY_DAYS,
        help="估計波動度的交易日數；研究計畫的方案一以 120 日、方案二以 60 日為基準",
    )
    parser.add_argument(
        "--volatility-lag",
        type=int,
        choices=(0, 20, 60),
        default=0,
        help="改用這麼多個交易日之前估計的波動度，供收斂檢定對照；不計算情境",
    )
    parser.add_argument(
        "--spread-set", choices=("base", "low", "high"), default="base", help="使用哪一組信用利差；三組分別執行，結果分開存"
    )
    formula.add_options(parser)
    options = parser.parse_args()
    model = formula.chosen(parser, options)
    if not os.environ.get("DATABASE_URL"):
        sys.exit("請設定 DATABASE_URL")
    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
    try:
        with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, connect_timeout=30) as conn:
            (latest,) = conn.execute("select max(trade_date) from core.stock_daily_price").fetchone()
            if latest is None:
                sys.exit("沒有股價資料")
            end = options.end or latest
            succeeded = run(
                conn,
                options.start or end,
                end,
                commit=commit,
                recompute=options.recompute,
                volatility_days=options.volatility_days,
                volatility_lag=options.volatility_lag,
                spread_set=options.spread_set,
                model=model,
            )
    except psycopg.Error as error:
        # 資料庫的錯誤訊息可能含主機與帳號，而 Actions 的紀錄是公開的
        sys.exit(f"資料庫錯誤 {type(error).__name__}")
    if not succeeded:
        sys.exit(1)


if __name__ == "__main__":
    main()
