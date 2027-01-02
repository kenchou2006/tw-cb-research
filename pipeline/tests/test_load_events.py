"""除權息、處置、重大訊息與還原係數的測試。資料是仿照來源格式編造的，不含真實行情。"""

import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import load_events as load  # noqa: E402
from load_open_data import BadRow  # noqa: E402

DAYS = [date(2027, 1, 4) + timedelta(days=i) for i in range(10)]


def twse(kind="息", cash="1.5", stock="", ratio="", price="", day="1160108", code="9001"):
    return {"Date": day, "Code": code, "Name": "測試", "Exdividend": kind, "StockDividendRatio": stock,
            "SubscriptionRatio": ratio, "SubscriptionPricePerShare": price, "CashDividend": cash}


def tpex(kind="除息", cash="0.50000000", stock="0.00000000", day="1160108", code="9002"):
    return {"ExRrightsExDividendDate": day, "SecuritiesCompanyCode": code, "ExRrightsExDividend": kind,
            "StockDividendRatio": stock, "SubscriptionRatioToNewSharesIssued": "0.00000000",
            "SubscriptionPricePerShare": "0.00", "CashDividend": cash}


def result(before="20.00", reference="19.50", day="1160108", code="9002"):
    return {"Date": day, "SecuritiesCompanyCode": code, "ClosePriceBeforeExRightsDiviend": before, "ExRightsDiviendQuote": reference}


# ---------------------------------------------------------------- 轉換


def amounts(event):
    return event.cash_dividend, event.stock_ratio, event.subscription_ratio


@pytest.mark.parametrize("row, expected", [
    (twse(), (1.5, 0, 0)),
    (twse(cash=""), (None, 0, 0)),
    (tpex(cash="0.00000000"), (None, 0, 0)),
    (twse("權", cash="", stock="0.1"), (0, 0.1, 0)),
    (twse("權", cash=""), (0, None, None)),
    (twse("權", cash="0", ratio="0.2", price="尚未公告"), (0, None, None)),
    (twse("權息", stock="0.05"), (1.5, 0.05, 0)),
    (twse("權", cash="", ratio="0.2", price="30"), (0, 0, 0.2)),
    (twse("權", cash="", ratio="0.2"), (0, None, None)),
])  # fmt: skip
def test_unpublished_amounts_stay_unknown(row, expected):
    found = amounts(load.parse_notice(row))
    assert [None if x is None else float(x) for x in found] == [None if x is None else pytest.approx(x) for x in expected]


def test_reference_price_formula():
    # 收盤 100，現金 2 元、每股配 0.1 股、每股可認 0.2 股、認購價 50：(100 − 2 + 10) ÷ 1.3
    event = load.parse_notice(twse("權息", "2", "0.1", "0.2", "50"))
    assert load.reference_price(event, 100) == pytest.approx(108 / 1.3)
    assert load.reference_price(load.parse_result(result()), 20) == pytest.approx(19.5)
    assert load.reference_price(load.parse_notice(twse(cash="")), 100) is None


@pytest.mark.parametrize("text", ["115/12/29～116/01/05", "1151229~1160105"])
def test_alert_period(text):
    alert = load.parse_alert({"Code": "9001", "DispositionPeriod": text, "ReasonsOfDisposition": "連續三次"})
    assert (alert.start_date, alert.end_date) == (date(2026, 12, 29), date(2027, 1, 5))


def test_unreadable_alert_period_is_rejected():
    with pytest.raises(BadRow):
        load.parse_alert({"Code": "9001", "DispositionPeriod": "即日起"})


def test_news_time_and_line_breaks():
    row = {"發言日期": "1160104", "發言時間": "70002", "公司代號": "9001", "主旨 ": "公告轉換公司\r\n債轉換價格調整", "說明": "內容 "}
    news = load.parse_news(row)
    assert news.announced_at == datetime(2027, 1, 4, 7, 0, 2)
    assert news.subject == "公告轉換公司債轉換價格調整" and news.detail == "內容"


# ---------------------------------------------------------------- 還原係數


def rates(month, one="1.577", two="1.542", ten="1.92800"):
    return dict(zip(["月", *load.RATE_COLUMNS.values()], [month, one, two, ten], strict=True))


def test_rates_are_used_only_after_they_are_published():
    found = load.parse_rates(rates("2026M11", two="-"))
    assert [(r.rate_date, r.tenor_years, float(r.rate)) for r in found] == [
        (date(2027, 1, 1), 1, 0.01577), (date(2027, 1, 1), 10, 0.01928)]  # fmt: skip
    assert load.parse_rates(rates("2026M12"))[0].rate_date == date(2027, 2, 1)
    assert load.parse_rates(rates("1990M05", ten="-")) == []
    with pytest.raises(BadRow):
        load.parse_rates(rates("2026/11"))


def event(ex_date, **amounts):
    return {ex_date: load.ExDate("9001", ex_date, **({"cash_dividend": 0, "stock_ratio": 0, "subscription_ratio": 0} | amounts))}


def factors(closes, events=None, known_from=DAYS[0]):
    return load.adjustment_factors(DAYS[: len(closes)], closes, events or {}, known_from)


def test_no_events_means_no_adjustment():
    assert factors([100, 101, None, 102]) == [1, 1, 1, 1]


def test_dividend_removes_the_drop_from_returns():
    closes = [100, 100, 95, 95]
    found = factors(closes, event(DAYS[2], cash_dividend=5))
    assert [c * f for c, f in zip(closes, found, strict=True)] == pytest.approx([95, 95, 95, 95])


def test_later_events_accumulate():
    closes = [100, 90, 90, 81]
    found = factors(closes, event(DAYS[1], cash_dividend=10) | event(DAYS[3], cash_dividend=9))
    assert found == pytest.approx([0.81, 0.9, 0.9, 1])


def test_ex_date_without_trading_applies_to_the_next_trade():
    found = factors([100, None, 95], event(DAYS[1], cash_dividend=5))
    assert found[0] == pytest.approx(0.95) and found[2] == 1


def test_earlier_days_are_unknown_when_the_cause_of_a_move_is_unknown():
    # 減資：來源沒有事件，只看得到超過漲跌幅限制的跳空
    assert factors([10, 10, 20, 20]) == [None, None, 1, 1]
    # 金額還沒公布的除權息
    assert factors([100, 99, 98], event(DAYS[1], cash_dividend=None)) == [None, 1, 1]
    # 小幅減資看不出跳空，但會停牌好幾天
    assert factors([10, *[None] * 6, 10.5])[0] is None
    assert factors([10, *[None] * 4, 10.5])[0] == 1


def test_days_before_the_archive_started_are_unknown():
    assert factors([100, 100, 100], known_from=DAYS[2]) == [None, 1, 1]


def test_last_price_before_the_archive_started_is_usable():
    """12/31 收盤後才開始存檔時，12/31 到下一個交易日的報酬仍然可以計算。"""
    assert factors([100], known_from=DAYS[1]) == [1]
    assert factors([100, 95], event(DAYS[1], cash_dividend=5), known_from=DAYS[1]) == [pytest.approx(0.95), 1]


def test_event_after_the_last_price_does_not_change_anything_yet():
    assert factors([100, 100], event(DAYS[5], cash_dividend=5)) == [1, 1]


# ---------------------------------------------------------------- 資料庫


@pytest.fixture(scope="module")
def database():
    url = os.environ["TEST_DATABASE_URL"]
    assert psycopg.conninfo.conninfo_to_dict(url).get("host") in ("localhost", "127.0.0.1"), "只能用本機的 PostgreSQL"
    test_url = psycopg.conninfo.make_conninfo(url, dbname="load_events_test")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("drop database if exists load_events_test")
        conn.execute("create database load_events_test")
    with psycopg.connect(test_url, autocommit=True) as conn:
        for path in sorted((ROOT / "db/migrations").glob("*.sql")):
            conn.execute(path.read_text(encoding="utf-8"))
    yield test_url
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("drop database load_events_test")


@pytest.fixture
def conn(database):
    with psycopg.connect(database, autocommit=True) as conn:
        conn.execute("truncate core.data_source, archive.open_data_snapshot cascade")
        conn.execute("insert into core.data_source values ('q', '行情', '測試', null, '測試', '測試', true)")
        conn.execute("insert into core.stock values ('9001', '甲', 'TWSE', null, 'q'), ('9002', '乙', 'TPEX', null, 'q')")
        for stock_id, closes in {"9001": [30, 30, 30, 30, 28.5], "9002": [20, 20, 20, 20, 19.5]}.items():
            for day, close in zip(DAYS, closes, strict=False):
                conn.execute(
                    "insert into core.stock_daily_price (stock_id, trade_date, close, volume, source_id) values (%s, %s, %s, 1, 'q')",
                    (stock_id, day, close))  # fmt: skip
        yield conn


def archive(conn, dataset, day, rows):
    conn.execute(
        """insert into archive.open_data_snapshot (dataset, data_date, revision, fetched_at, row_count, content_sha256, url, body)
           values (%s, %s, 1, %s, %s, 'x', 'x', %s)""",
        (dataset, day, datetime(2027, 1, 4, tzinfo=timezone.utc), len(rows), json.dumps(rows, ensure_ascii=False)))  # fmt: skip


def run(database_conn, **options):
    """用正式環境的帳號權限執行。"""
    database_conn.execute("set role open_data_loader")
    try:
        return load.run(database_conn, **options)
    finally:
        database_conn.execute("reset role")
        database_conn.row_factory = psycopg.rows.tuple_row


def stored_factors(conn, stock_id):
    query = "select adjustment_factor from core.stock_daily_price where stock_id = %s order by trade_date"
    return [None if f is None else float(f) for (f,) in conn.execute(query, (stock_id,))]


def test_events_from_the_archive_adjust_past_prices(conn):
    archive(conn, "exright_twse", DAYS[2], [twse(cash=""), twse(code="1234")])
    archive(conn, "exnotice_tpex", DAYS[0], [tpex()])
    assert run(conn)
    # 上市的金額還沒公布，除息日前的股價無法還原
    assert stored_factors(conn, "9001") == [None, None, None, None, 1]
    assert stored_factors(conn, "9002") == pytest.approx([0.975] * 4 + [1])
    archive(conn, "exright_twse", DAYS[3], [twse()])
    archive(conn, "exright_tpex", DAYS[4], [result(reference="19.00")])
    assert run(conn)
    # 上市從第三天才開始存檔：第二天到第三天的報酬可以計算，再往前就不確定有沒有除權息
    assert stored_factors(conn, "9001") == [None, *[pytest.approx(0.95)] * 3, 1]
    assert stored_factors(conn, "9002") == pytest.approx([0.95] * 4 + [1]), "公布的參考價優先"


def test_cancelled_or_postponed_event_is_removed(conn):
    archive(conn, "exright_twse", DAYS[0], [twse()])
    run(conn)
    archive(conn, "exright_twse", DAYS[1], [twse(day="1160120")])
    run(conn)
    assert conn.execute("select ex_date from core.stock_ex_date").fetchall() == [(date(2027, 1, 20),)]
    # 除息日過了以後，來源不再列出，但事件要保留
    archive(conn, "exright_twse", date(2027, 1, 20), [twse(day="1160205", code="1234")])
    run(conn)
    assert len(conn.execute("select 1 from core.stock_ex_date").fetchall()) == 1


def test_only_bond_related_news_of_issuers_is_kept(conn):
    news = {"發言日期": "1160104", "發言時間": "70002", "主旨 ": "公告本公司轉換公司債行使贖回權", "說明": "x"}
    archive(conn, "news_twse", DAYS[0], [news | {"公司代號": "9001"}, news | {"公司代號": "1234"},
                                         news | {"公司代號": "9001", "主旨 ": "公告董事會決議"}])  # fmt: skip
    archive(conn, "punish_twse", DAYS[0], [{"Code": "9001", "DispositionPeriod": "116/01/05～116/01/11", "ReasonsOfDisposition": "x"}])
    assert run(conn) and run(conn, everything=True)
    assert conn.execute("select stock_id, subject from core.bond_news").fetchall() == [("9001", "公告本公司轉換公司債行使贖回權")]
    assert conn.execute("select end_date from core.stock_alert").fetchall() == [(date(2027, 1, 11),)]


def test_monthly_rates_are_loaded_and_corrected(conn):
    archive(conn, "rates_cbc", DAYS[0], [rates("2026M10"), rates("2026M11")])
    assert run(conn)
    archive(conn, "rates_cbc", DAYS[1], [rates("2026M10"), rates("2026M11", ten="1.95")])
    assert run(conn)
    stored = conn.execute("select rate_date, tenor_years, rate from core.risk_free_rate order by 1, 2").fetchall()
    assert len(stored) == 6 and stored[-1] == (date(2027, 1, 1), 10, Decimal("0.019500"))
