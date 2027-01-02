"""把存檔的除權息、處置股票、重大訊息與利率整理進 core，並計算還原係數。

用法：
  DATABASE_URL=... python pipeline/load_events.py         只處理還沒匯入的存檔
  DATABASE_URL=... python pipeline/load_events.py --all   全部重新處理（改過轉換規則後使用）

要在 load_open_data.py 之後執行，因為只處理可轉債的發行公司。
"""

from __future__ import annotations

import os
import re
import sys
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import psycopg
from psycopg.rows import dict_row

from load_open_data import BadRow, day, each_snapshot, number, positive, required, save_sources, snapshots

# 漲跌幅限制 10%，升降單位可能讓實際幅度略大
MAX_MOVE = 0.105
# 連續這麼多個交易日沒有成交，可能是減資或面額變更而停牌，恢復後的股價不能直接相比
MAX_HALT = 5
NEWS = re.compile(r"轉換公司債|轉換債|轉換價|可轉債|減資|面額變更|變更.{0,6}面額")


# ---------------------------------------------------------------- 逐列轉換


@dataclass(frozen=True)
class ExDate:
    stock_id: str
    ex_date: date
    cash_dividend: float | None = None
    stock_ratio: float | None = None
    subscription_ratio: float | None = None
    subscription_price: float | None = None
    previous_close: float | None = None
    reference_price: float | None = None


def parse_notice(row):
    """上市與上櫃的除權息預告。金額還沒公布時，來源是空白或 0。"""
    kind = (row.get("Exdividend") or row["ExRrightsExDividend"]).strip()
    cash = positive(row, "CashDividend")
    stock = positive(row, "StockDividendRatio")
    subscription = positive(row, "SubscriptionRatio", "SubscriptionRatioToNewSharesIssued")
    price = positive(row, "SubscriptionPricePerShare")
    if "息" not in kind and "權" not in kind:
        raise BadRow(f"看不懂的除權息類別：{kind!r}")
    # 只除息時沒有配股，只除權時沒有現金股利；該有的數字沒有時留空，不當成 0
    shares_known = "權" not in kind or stock is not None or subscription is not None
    if subscription is not None and price is None:
        shares_known = False
    return ExDate(
        stock_id=(row.get("Code") or row["SecuritiesCompanyCode"]).strip(),
        ex_date=required(day(row, "Date" if "Code" in row else "ExRrightsExDividendDate"), "除權息日"),
        cash_dividend=cash if "息" in kind else 0,
        stock_ratio=(stock or 0) if shares_known else None,
        subscription_ratio=(subscription or 0) if shares_known else None,
        subscription_price=price,
    )


def parse_result(row):
    """上櫃除權息計算結果，直接有參考價。"""
    return ExDate(
        stock_id=row["SecuritiesCompanyCode"].strip(),
        ex_date=required(day(row, "Date"), "除權息日"),
        previous_close=required(positive(row, "ClosePriceBeforeExRightsDiviend"), "除權息前收盤價"),
        reference_price=required(positive(row, "ExRightsDiviendQuote"), "除權息參考價"),
    )


@dataclass(frozen=True)
class Alert:
    stock_id: str
    start_date: date
    end_date: date
    note: str


def parse_alert(row):
    dates = re.findall(r"(\d{3})/?(\d{2})/?(\d{2})", row["DispositionPeriod"])
    if len(dates) != 2:
        raise BadRow(f"看不懂的處置期間：{row['DispositionPeriod']!r}")
    start, end = (date(int(y) + 1911, int(m), int(d)) for y, m, d in dates)
    if end < start:
        raise BadRow("處置期間顛倒")
    note = (row.get("ReasonsOfDisposition") or row.get("DispositionReasons") or "").strip()
    return Alert((row.get("Code") or row["SecuritiesCompanyCode"]).strip(), start, end, note)


@dataclass(frozen=True)
class News:
    stock_id: str
    announced_at: datetime
    subject: str
    detail: str


def parse_news(row):
    # 上市的欄位名稱是「主旨 」，後面多一個空格
    row = {key.strip(): value for key, value in row.items()}
    clock = row["發言時間"].strip().zfill(6)
    try:
        spoken = timedelta(hours=int(clock[:-4]), minutes=int(clock[-4:-2]), seconds=int(clock[-2:]))
    except ValueError:
        raise BadRow(f"看不懂的發言時間：{clock!r}") from None
    midnight = datetime.combine(required(day(row, "發言日期"), "發言日期"), datetime.min.time())
    return News(
        stock_id=(row.get("公司代號") or row["SecuritiesCompanyCode"]).strip(),
        announced_at=midnight + spoken,
        # 來源會在字中間斷行
        subject=re.sub(r"\s+", "", row["主旨"]),
        detail=row["說明"].strip(),
    )


@dataclass(frozen=True)
class Rate:
    rate_date: date
    tenor_years: int
    rate: float


# 只用每個月幾乎都有的序列。三年期與五年期公債只有發行的月份才有數字，混用會讓利率忽高忽低
RATE_COLUMNS = {1: "央行單券-CDs-1年期(%)", 2: "央行單券-CDs-2年期(%)", 10: "十年期政府公債次級市場利率(%)"}


def parse_rates(row):
    """一個月的利率。次月才公布，所以從隔兩個月的第一天起才使用。"""
    found = re.fullmatch(r"(\d{4})M(\d{2})", row["月"].strip())
    if not found or not 1 <= int(found[2]) <= 12:
        raise BadRow(f"看不懂的月份：{row['月']!r}")
    months = int(found[1]) * 12 + int(found[2]) + 1
    values = {tenor: positive(row, column) for tenor, column in RATE_COLUMNS.items()}
    # 早期沒有十年期，只有短期利率不能代表較長的年限
    if values[10] is None:
        return []
    return [Rate(date(months // 12, months % 12 + 1, 1), tenor, value / 100) for tenor, value in values.items() if value]


# ---------------------------------------------------------------- 還原係數


def reference_price(event: ExDate, close: float) -> float | None:
    """除權息參考價。上櫃用公布的數字；上市依證交所的公式計算，不含升降單位的進位。"""
    if event.reference_price and event.previous_close:
        return close * float(event.reference_price) / float(event.previous_close)
    parts = (event.cash_dividend, event.stock_ratio, event.subscription_ratio)
    if any(part is None for part in parts):
        return None
    cash, stock, subscription = map(float, parts)
    paid = subscription * float(event.subscription_price or 0)
    price = (close - cash + paid) / (1 + stock + subscription)
    return price if price > 0 else None


def adjustment_factors(
    days: Sequence[date], closes: Sequence[float | None], events: Mapping[date, ExDate], known_from: date
) -> list[float | None]:
    """每個交易日的還原係數，最新一天是 1；close × 係數就是可以互相比較的股價。

    從最新一天往回推。遇到無法解釋的跳空、金額不明的除權息，或長時間停牌時，更早的日子都是 None，
    因為無法確定要調整多少。known_from 是第一次存到除權息資料的日期，
    更早發生的除權息不一定看得到，所以在那之前的最後一個交易日可以用，再往前也是 None。
    """
    result: list[float | None] = [None] * len(days)
    ex_dates = sorted(events)
    factor = 1.0
    for i in range(len(days) - 1, -1, -1):
        # 這一天的係數取決於到下一個交易日為止的事件，所以只要下一個交易日已有資料就能確定
        if i + 1 < len(days) and days[i + 1] < known_from:
            break
        result[i] = factor
        if closes[i] is None:
            continue
        previous = next((k for k in range(i - 1, -1, -1) if closes[k] is not None), None)
        if previous is None or i - previous > MAX_HALT:
            break
        reference = closes[previous]
        for ex_date in ex_dates[bisect_right(ex_dates, days[previous]) : bisect_right(ex_dates, days[i])]:
            reference = reference_price(events[ex_date], reference)
            if reference is None:
                return result
        if abs(closes[i] / reference - 1) > MAX_MOVE:
            break
        factor *= reference / closes[previous]
    return result


# ---------------------------------------------------------------- 匯入


def bodies(conn, snapshot):
    return conn.execute(
        "select body from archive.open_data_snapshot where snapshot_id = %s", (snapshot["snapshot_id"],)
    ).fetchone()["body"]


def issuers(conn) -> set[str]:
    return {row["stock_id"] for row in conn.execute("select stock_id from core.stock")}


def source_of(snapshot) -> str:
    kind, market = snapshot["dataset"].split("_")
    return {"exright": f"{market}_exright", "exnotice": f"{market}_exright", "punish": f"{market}_alerts", "news": f"{market}_news", "rates": f"{market}_rates"}[kind]


def parse_all(function, rows, stocks, report):
    """只轉換發行公司的列。"""
    key = lambda row: (row.get("Code") or row.get("SecuritiesCompanyCode") or row.get("公司代號") or "").strip()  # noqa: E731
    items = [report.parse(function, row, key(row)) for row in rows if key(row) in stocks]
    return [item for item in items if item]


def load_ex_dates(conn, everything):
    stocks = issuers(conn)

    def load(snapshot, report):
        source, seen = source_of(snapshot), snapshot["data_date"]
        result = snapshot["dataset"] == "exright_tpex"
        items = parse_all(parse_result if result else parse_notice, bodies(conn, snapshot), stocks, report)
        if not result:
            # 還沒發生、這一份卻沒有的預告，表示取消或改期
            conn.execute(
                "delete from core.stock_ex_date where source_id = %s and ex_date > %s and not (stock_id || ex_date::text) = any(%s)",
                (source, seen, [f"{item.stock_id}{item.ex_date}" for item in items]),
            )
        with conn.cursor() as cursor:
            cursor.executemany(
                """insert into core.stock_ex_date as t (stock_id, ex_date, cash_dividend, stock_ratio, subscription_ratio,
                     subscription_price, previous_close, reference_price, source_id)
                   values (%(stock_id)s, %(ex_date)s, %(cash_dividend)s, %(stock_ratio)s, %(subscription_ratio)s,
                     %(subscription_price)s, %(previous_close)s, %(reference_price)s, %(source)s)
                   on conflict (stock_id, ex_date) do update set
                     cash_dividend = coalesce(excluded.cash_dividend, t.cash_dividend),
                     stock_ratio = coalesce(excluded.stock_ratio, t.stock_ratio),
                     subscription_ratio = coalesce(excluded.subscription_ratio, t.subscription_ratio),
                     subscription_price = coalesce(excluded.subscription_price, t.subscription_price),
                     previous_close = coalesce(excluded.previous_close, t.previous_close),
                     reference_price = coalesce(excluded.reference_price, t.reference_price)
                   where t.source_id = excluded.source_id""",
                [vars(item) | {"source": source} for item in items],
            )

    return each_snapshot(conn, snapshots(conn, ["exright_", "exnotice_"], everything=everything), load, source_of)


def load_alerts(conn, everything):
    stocks = issuers(conn)

    def load(snapshot, report):
        items = parse_all(parse_alert, bodies(conn, snapshot), stocks, report)
        with conn.cursor() as cursor:
            cursor.executemany(
                """insert into core.stock_alert values (%(stock_id)s, %(start_date)s, %(end_date)s, %(note)s, %(source)s)
                   on conflict (stock_id, start_date) do update set end_date = excluded.end_date, note = excluded.note""",
                [vars(item) | {"source": source_of(snapshot)} for item in items],
            )

    return each_snapshot(conn, snapshots(conn, ["punish_"], everything=everything), load, source_of)


def load_news(conn, everything):
    stocks = issuers(conn)

    def load(snapshot, report):
        items = parse_all(parse_news, bodies(conn, snapshot), stocks, report)
        with conn.cursor() as cursor:
            cursor.executemany(
                """insert into core.bond_news values (%(stock_id)s, %(announced_at)s, %(subject)s, %(detail)s, %(source)s)
                   on conflict (stock_id, announced_at, subject) do update set detail = excluded.detail""",
                [vars(item) | {"source": source_of(snapshot)} for item in items if NEWS.search(item.subject)],
            )

    return each_snapshot(conn, snapshots(conn, ["news_"], everything=everything), load, source_of)


def load_rates(conn, everything):
    def load(snapshot, report):
        months = [report.parse(parse_rates, row, row["月"]) for row in bodies(conn, snapshot)]
        with conn.cursor() as cursor:
            cursor.executemany(
                """insert into core.risk_free_rate as t values (%(rate_date)s, %(tenor_years)s, %(rate)s, %(source)s)
                   on conflict (rate_date, tenor_years) do update set rate = excluded.rate where t.source_id = excluded.source_id""",
                [vars(rate) | {"source": source_of(snapshot)} for month in months for rate in month or ()],
            )

    return each_snapshot(conn, snapshots(conn, ["rates_"], everything=everything), load, source_of)


def update_factors(conn):
    """每次都全部重算：新的除權息會改變之前所有日子的係數。"""
    known = {
        row["market"]: row["since"]
        for row in conn.execute(
            """select case dataset when 'exright_twse' then 'TWSE' else 'TPEX' end as market, min(data_date) as since
               from archive.open_data_snapshot where dataset in ('exright_twse', 'exnotice_tpex') group by 1"""
        )
    }
    events = defaultdict(dict)
    for row in conn.execute("select * from core.stock_ex_date"):
        row.pop("source_id")
        events[row["stock_id"]][row["ex_date"]] = ExDate(**row)
    prices = defaultdict(list)
    for row in conn.execute(
        """select stock_id, trade_date, close, adjustment_factor, market from core.stock_daily_price
           join core.stock using (stock_id) order by stock_id, trade_date"""
    ):
        prices[row["stock_id"]].append(row)
    changes = []
    for stock_id, rows in prices.items():
        since = known.get(rows[0]["market"])
        if since is None:
            continue
        closes = [None if row["close"] is None else float(row["close"]) for row in rows]
        factors = adjustment_factors([row["trade_date"] for row in rows], closes, events[stock_id], since)
        for row, factor in zip(rows, factors, strict=True):
            old = row["adjustment_factor"]
            if (old is None) != (factor is None) or (factor is not None and abs(float(old) - factor) > 1e-9):
                changes.append((factor, stock_id, row["trade_date"]))
    with conn.transaction(), conn.cursor() as cursor:
        cursor.executemany(
            "update core.stock_daily_price set adjustment_factor = %s where stock_id = %s and trade_date = %s", changes
        )
    print(f"更新 {len(changes)} 筆還原係數", flush=True)


def run(conn, *, everything=False):
    """回傳是否全部成功。conn 必須是 autocommit。"""
    conn.row_factory = dict_row
    save_sources(conn)
    succeeded = all([step(conn, everything) for step in (load_ex_dates, load_alerts, load_news, load_rates)])
    update_factors(conn)
    return succeeded


def main():
    if sys.argv[1:] not in ([], ["--all"]) or not os.environ.get("DATABASE_URL"):
        sys.exit("請設定 DATABASE_URL；要全部重新處理時加上 --all")
    try:
        with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, connect_timeout=30) as conn:
            succeeded = run(conn, everything=sys.argv[1:] == ["--all"])
    except psycopg.Error as error:
        sys.exit(f"資料庫錯誤 {type(error).__name__}")
    if not succeeded:
        sys.exit(1)


if __name__ == "__main__":
    main()
