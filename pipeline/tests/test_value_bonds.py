"""評價接資料庫的測試。股價、條款、利率與利差全部是編造的。"""

import math
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

pytest.importorskip("numpy")
psycopg = pytest.importorskip("psycopg")
if "TEST_DATABASE_URL" not in os.environ:
    pytest.skip("需要 TEST_DATABASE_URL", allow_module_level=True)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import value_bonds  # noqa: E402
from cb_pricing import DefaultModel  # noqa: E402
from cb_pricing.daily import CallTerm, StockDay, Terms, value_day  # noqa: E402
from cb_pricing.estimates import historical_volatility  # noqa: E402

START = date(2025, 1, 1)
DAYS = [START + timedelta(days=i) for i in range(260) if (START + timedelta(days=i)).weekday() < 5][:140]
LAST = DAYS[-1]
CLOSES = [round(50 + 4 * math.sin(i / 7) + (i % 3), 2) for i in range(len(DAYS))]
MATURITY, PUT = date(2027, 9, 1), date(2026, 9, 1)


@pytest.fixture(scope="module")
def database():
    url = os.environ["TEST_DATABASE_URL"]
    info = psycopg.conninfo.conninfo_to_dict(url)
    assert info.get("host") in ("localhost", "127.0.0.1"), "測試會建立與刪除資料庫，只能用本機的 PostgreSQL"
    test_url = psycopg.conninfo.make_conninfo(url, dbname="value_bonds_test")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("drop database if exists value_bonds_test")
        conn.execute("create database value_bonds_test")
    with psycopg.connect(test_url, autocommit=True) as conn:
        for path in sorted((ROOT / "db/migrations").glob("*.sql")):
            conn.execute(path.read_text())
    yield test_url
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("drop database value_bonds_test")


@pytest.fixture
def conn(database):
    with psycopg.connect(database, autocommit=True) as conn:
        conn.execute("truncate core.data_source, core.model_run cascade")
        conn.execute("insert into core.data_source values ('made-up', '編造', '測試', null, '測試', '測試', true)")
        conn.execute("insert into core.stock values ('9001', '測試公司', 'TWSE', null, 'made-up')")
        conn.execute(
            """insert into core.bond (bond_code, name, stock_id, issue_date, maturity_date, conversion_start_date,
                 conversion_end_date, issue_amount, maturity_redemption_price, is_secured, source_id,
                 conversion_price_known_through, call_terms_known)
               values ('90011', '測試一', '9001', '2024-09-01', %s, '2024-12-01', %s, 1e9, 100, false, 'made-up', %s, true)""",
            (MATURITY, MATURITY, LAST),
        )
        conn.execute("insert into core.conversion_price values ('90011', '2024-09-01', 52, null, 'issue', 'made-up')")
        conn.execute(
            "insert into core.conversion_price values ('90011', %s, 50, null, 'dividend', 'made-up')", (DAYS[100],)
        )
        conn.execute("insert into core.put_schedule values ('90011', %s, 101, 'made-up')", (PUT,))
        conn.execute(
            """insert into core.call_term values ('90011', '2024-12-01', '2027-07-20', 'price_trigger', 1.3, 30, 100, 'made-up'),
                 ('90011', '2024-12-01', '2027-07-20', 'small_balance', 0.1, null, 100, 'made-up')"""
        )
        conn.execute("insert into core.credit_spread values ('90011', '2025-01-01', 0.02, '測試', 'made-up')")
        conn.execute(
            "insert into core.risk_free_rate values (%s, 2, 0.014, 'made-up'), (%s, 5, 0.017, 'made-up')", (LAST, LAST)
        )
        with conn.cursor() as cursor:
            cursor.executemany(
                """insert into core.stock_daily_price (stock_id, trade_date, close, volume, adjustment_factor, source_id)
                   values ('9001', %s, %s, 1000, 1, 'made-up')""",
                list(zip(DAYS, CLOSES, strict=True)),
            )
        yield conn


def run(conn, **options):
    return value_bonds.run(
        conn, options.pop("start", LAST), options.pop("end", LAST), commit="test", workers=1, **options
    )


def reasons(conn):
    return [r[0] for r in conn.execute("select reason from core.valuation_skip order by trade_date")]


def prices(conn):
    return conn.execute("select trade_date, theoretical_price from core.valuation order by trade_date").fetchall()


def test_stored_value_matches_direct_calculation(conn):
    assert run(conn)
    terms = Terms(
        MATURITY,
        ((date(2024, 9, 1), 52.0), (DAYS[100], 50.0)),
        date(2024, 12, 1),
        MATURITY,
        ((PUT, 101.0),),
        CallTerm(date(2024, 12, 1), date(2027, 7, 20), 1.3, 30),
    )
    history = [StockDay(d, c) for d, c in zip(DAYS, CLOSES, strict=True)]
    years = (MATURITY - LAST).days / 365
    rate = math.log(1 + 0.014 + (0.017 - 0.014) * (years - 2) / 3)
    expected = value_day(terms, history, LAST, risk_free_rate=rate, credit_spread=0.02)
    row = conn.execute(
        """select theoretical_price, delta, stock_price, conversion_price, volatility, credit_spread, risk_free_rate
           from core.valuation"""
    ).fetchone()
    wanted = (expected.theoretical_price, expected.delta, CLOSES[-1], 50, expected.volatility, 0.02, rate)
    assert [float(x) for x in row] == pytest.approx(wanted, abs=6e-5)
    assert reasons(conn) == []


def scenario_days(conn):
    query = "select trade_date, count(*) from core.valuation_scenario group by 1 order by 1"
    return conn.execute(query).fetchall()


def test_month_end_scenarios_are_kept_for_the_study(conn):
    """一次回補與逐日執行，留下的情境要相同：月底 9 種、最新一天 45 種。"""
    month_end = next(a for a, b in zip(DAYS[-25:], DAYS[-24:], strict=False) if a.month != b.month)
    start = DAYS[DAYS.index(month_end) - 1]
    conn.execute("insert into core.risk_free_rate values (%s, 3, 0.015, 'made-up')", (start,))
    days = DAYS[DAYS.index(start) : DAYS.index(start) + 4]
    expected = [(month_end, 9), (days[-1], 45)]
    run(conn, start=start, end=days[-1])
    assert scenario_days(conn) == expected
    conn.execute("truncate core.model_run cascade")
    for day in days:
        run(conn, start=day, end=day)
    assert scenario_days(conn) == expected


def test_days_already_meeting_the_call_condition_are_marked(conn):
    run(conn)
    assert conn.execute("select call_condition_met from core.valuation").fetchall() == [(False,)]
    conn.execute("update core.stock_daily_price set close = 70 where trade_date >= %s", (DAYS[-30],))
    run(conn, recompute=True)
    assert conn.execute("select call_condition_met, theoretical_price from core.valuation").fetchall() == [(True, 140)]


def test_sixty_day_volatility_needs_less_history_and_is_a_separate_run(conn):
    conn.execute("delete from core.stock_daily_price where trade_date < %s", (DAYS[-61],))
    run(conn)
    assert "股價歷史不足" in reasons(conn)[0]
    run(conn, volatility_days=60)
    assert len(prices(conn)) == 1
    runs = conn.execute("select parameters->>'volatility_days' from core.model_run order by 1").fetchall()
    assert runs == [("120",), ("60",)]


def test_earlier_volatility_is_a_separate_run_without_scenarios(conn):
    run(conn, volatility_days=60)
    run(conn, volatility_days=60, volatility_lag=20)
    found = conn.execute(
        """select parameters->>'volatility_lag', v.volatility::float8, (select count(*) from core.valuation_scenario s where s.model_run_id = v.model_run_id)
           from core.valuation v join core.model_run using (model_run_id) order by model_run_id"""
    ).fetchall()
    history = CLOSES[-81:-20]
    assert [(lag, count) for lag, _, count in found] == [(None, 45), ("20", 0)]
    assert found[1][1] == pytest.approx(historical_volatility(history).value, abs=1e-6)


def test_spread_sets_are_valued_separately(conn):
    conn.execute("insert into core.credit_spread values ('90011', '2025-01-01', 0.04, '測試', 'made-up', 'high')")
    run(conn)
    run(conn, spread_set="high")
    found = conn.execute(
        """select coalesce(parameters->>'spread_set', 'base'), v.credit_spread::float8, v.theoretical_price
           from core.valuation v join core.model_run using (model_run_id) order by 1"""
    ).fetchall()
    assert [row[:2] for row in found] == [("base", 0.02), ("high", 0.04)]
    assert found[1][2] < found[0][2]
    # 沒有設定的那一組不會拿其他組代替
    run(conn, spread_set="low")
    assert reasons(conn) == ["沒有信用利差"]


# 加入第二個公式以前，主要公式在這份編造資料上的版本、參數與結果
OLD_VERSION = ("tf-1", {"model": "Tsiveriotis-Fernandes", "volatility_days": 120, "ignored_terms": ["small_balance", "conversion_suspension"]})
OLD_RESULT = (125.4144, 0.602202)
SECOND = DefaultModel(recovery=0.4, stock_drop=0.3)


def everything(conn, run_id):
    return [
        conn.execute(f"select * from core.{table} where model_run_id = %s order by 2, 3, 4, 5, 6", (run_id,)).fetchall()
        for table in ("valuation", "valuation_scenario")
    ]


def test_second_formula_leaves_the_main_results_as_they_were(conn):
    """已經存在的主要公式版本要繼續使用，結果和加入第二個公式以前相同。"""
    version, parameters = OLD_VERSION
    (old,) = conn.execute(
        "insert into core.model_run (kind, model_version, git_commit, parameters) values ('valuation', %s, 'x', %s) returning model_run_id",
        (version, psycopg.types.json.Jsonb(parameters)),
    ).fetchone()
    run(conn)
    before = everything(conn, old)
    assert len(before[0]) == 1 and len(before[1]) == 45
    found = conn.execute("select theoretical_price::float8, delta::float8 from core.valuation").fetchall()
    assert found == [pytest.approx(OLD_RESULT, abs=1e-6)]
    run(conn, model=SECOND)
    assert everything(conn, old) == before
    run(conn, recompute=True)
    assert everything(conn, old) == before
    assert conn.execute("select count(*) from core.model_run").fetchone() == (2,)


def test_second_formula_is_stored_apart_with_its_settings(conn):
    run(conn)
    run(conn, model=SECOND)
    run(conn, model=DefaultModel(0.4, 1.0))
    run(conn, model=SECOND)
    found = conn.execute(
        """select model_version, parameters->>'model', (parameters->>'recovery')::float8, (parameters->>'stock_drop')::float8, v.theoretical_price::float8
           from core.valuation v join core.model_run using (model_run_id) order by model_run_id"""
    ).fetchall()
    assert [row[:4] for row in found] == [
        ("tf-1", "Tsiveriotis-Fernandes", None, None),
        ("afv-1", "Ayache-Forsyth-Vetzal", 0.4, 0.3),
        ("afv-1", "Ayache-Forsyth-Vetzal", 0.4, 1.0),
    ]
    assert len({row[4] for row in found}) == 3


def test_second_formula_is_also_used_for_its_scenarios(conn):
    """情境用來判斷偏誤是否穩定，若仍用主要公式，兩個公式就混在一起了。"""
    run(conn, model=SECOND)
    run(conn)
    found = conn.execute(
        """select s.theoretical_price::float8, v.theoretical_price::float8 from core.valuation_scenario s
           join core.valuation v using (model_run_id, bond_code, trade_date)
           where stock_change = 0 and volatility_change = 0 and credit_spread_change = 0 order by model_run_id"""
    ).fetchall()
    assert [scenario for scenario, _ in found] == [price for _, price in found]
    assert found[0] != found[1]


def test_scenarios_are_stored_for_the_last_day_only(conn):
    conn.execute("insert into core.risk_free_rate values (%s, 3, 0.015, 'made-up')", (DAYS[-2],))
    run(conn, start=DAYS[-2])
    assert [r[0] for r in prices(conn)] == DAYS[-2:]
    rows = conn.execute(
        "select trade_date, stock_change, volatility_change, credit_spread_change from core.valuation_scenario"
    )
    rows = rows.fetchall()
    assert len(rows) == 45 and {r[0] for r in rows} == {LAST}
    base = conn.execute(
        """select s.theoretical_price = v.theoretical_price from core.valuation_scenario s
           join core.valuation v using (model_run_id, bond_code, trade_date)
           where stock_change = 0 and volatility_change = 0 and credit_spread_change = 0"""
    ).fetchall()
    assert base == [(True,)]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("update core.stock_daily_price set adjustment_factor = null where trade_date = '2025-05-01'", "還原"),
        ("update core.bond set conversion_price_known_through = '2025-02-01'", "轉換價"),
        ("update core.bond set conversion_price_known_through = null", "轉換價"),
        ("delete from core.conversion_price", "轉換價"),
        ("update core.bond set maturity_redemption_price = null", "到期贖回價"),
        ("update core.bond set call_terms_known = false", "贖回條款"),
        ("insert into core.call_term values ('90011', '2025-12-01', '2027-07-20', 'price_trigger', 1.5, 30, 100, 'made-up')", "贖回條款"),
        ("update core.put_schedule set put_price = null", "賣回價"),
        ("update core.bond set conversion_start_date = null", "轉換期間"),
        ("update core.bond set coupon_rate = 0.01", "票息"),
        ("delete from core.credit_spread", "信用利差"),
        ("update core.credit_spread set effective_date = '2026-01-01'", "信用利差"),
        ("delete from core.risk_free_rate", "無風險利率"),
        ("update core.risk_free_rate set rate_date = '2025-01-01'", "無風險利率"),
        ("update core.risk_free_rate set rate_date = '2026-01-01'", "無風險利率"),
        ("delete from core.stock_daily_price where trade_date < '2025-05-01'", "股價歷史不足"),
        ("update core.stock_daily_price set close = null where trade_date = (select max(trade_date) from core.stock_daily_price)", "收盤價"),
        ("insert into core.bond_event (bond_code, event_type, start_date, source_id) values ('90011', 'call', '2025-06-01', 'made-up')", "贖回程序"),
    ],
)  # fmt: skip
def test_missing_input_is_recorded_instead_of_guessed(conn, change, reason):
    conn.execute(change)
    assert run(conn)
    assert prices(conn) == []
    (found,) = reasons(conn)
    assert reason in found


def test_past_put_without_a_price_does_not_matter(conn):
    conn.execute("insert into core.put_schedule values ('90011', '2025-02-03', null, 'made-up')")
    run(conn)
    assert reasons(conn) == [] and len(prices(conn)) == 1


def test_later_information_does_not_change_an_earlier_value(conn):
    conn.execute("insert into core.risk_free_rate values (%s, 3, 0.015, 'made-up')", (DAYS[-5],))
    run(conn, start=DAYS[-5], end=DAYS[-5])
    before = prices(conn)
    assert len(before) == 1
    later = DAYS[-4]
    conn.execute("insert into core.conversion_price values ('90011', %s, 30, null, 'reset', 'made-up')", (later,))
    conn.execute("insert into core.credit_spread values ('90011', %s, 0.2, '測試', 'made-up')", (later,))
    conn.execute("insert into core.risk_free_rate values (%s, 3, 0.1, 'made-up')", (later,))
    conn.execute(
        "insert into core.bond_event (bond_code, event_type, start_date, source_id) values ('90011', 'call', %s, 'made-up')",
        (later,),
    )
    conn.execute("update core.stock_daily_price set close = 99 where trade_date >= %s", (later,))
    run(conn, start=DAYS[-5], end=DAYS[-5], recompute=True)
    assert prices(conn) == before


def test_day_missing_for_this_stock_counts_as_a_day_without_trading(conn):
    """其他股票有交易、這檔沒有資料的日子，不能當成不存在，否則波動度會高估。"""
    conn.execute("insert into core.stock values ('9002', '另一家', 'TWSE', null, 'made-up')")
    conn.execute(
        """insert into core.stock_daily_price (stock_id, trade_date, close, volume, source_id)
           select '9002', trade_date, 10, 1, 'made-up' from core.stock_daily_price"""
    )
    run(conn)
    marked = "update core.stock_daily_price set close = null where stock_id = '9001' and trade_date = %s"
    conn.execute(marked, (DAYS[60],))
    run(conn, recompute=True)
    without_close = prices(conn)
    conn.execute("delete from core.stock_daily_price where stock_id = '9001' and trade_date = %s", (DAYS[60],))
    run(conn, recompute=True)
    assert prices(conn) == without_close


def test_running_again_adds_nothing_and_filling_a_gap_clears_the_reason(conn):
    conn.execute("update core.bond set call_terms_known = false")
    run(conn)
    assert len(reasons(conn)) == 1
    conn.execute("update core.bond set call_terms_known = true")
    run(conn)
    assert reasons(conn) == [] and len(prices(conn)) == 1
    conn.execute("update core.valuation set theoretical_price = 1")
    run(conn)
    assert float(prices(conn)[0][1]) == 1, "已有結果時不重算"
    run(conn, recompute=True)
    assert float(prices(conn)[0][1]) > 90
    assert conn.execute("select count(*) from core.model_run").fetchone() == (1,)


def test_recompute_removes_a_value_that_can_no_longer_be_supported(conn):
    run(conn)
    conn.execute("update core.bond set call_terms_known = false")
    run(conn, recompute=True)
    assert prices(conn) == [] and len(reasons(conn)) == 1


def test_days_outside_the_life_of_the_bond_are_ignored(conn):
    conn.execute("update core.bond set issue_date = %s, delisted_date = %s", (DAYS[-3], DAYS[-1]))
    run(conn, start=DAYS[-6])
    dates = [
        r[0]
        for r in conn.execute("select trade_date from core.valuation union select trade_date from core.valuation_skip")
    ]
    assert sorted(dates) == DAYS[-3:-1]


def test_unexpected_error_in_one_bond_is_reported_but_does_not_stop_the_rest(conn, monkeypatch):
    conn.execute(
        """insert into core.bond (bond_code, name, stock_id, issue_date, maturity_date, issue_amount, is_secured, source_id)
           values ('90012', '測試二', '9001', '2024-09-01', '2027-09-01', 1e9, false, 'made-up')"""
    )
    monkeypatch.setattr(value_bonds, "value_day", lambda *a, **k: 1 / 0)
    assert not run(conn)
    assert any("計算錯誤" in r for r in reasons(conn)) and len(reasons(conn)) == 2


def test_results_stay_hidden_until_the_model_is_published(conn):
    run(conn)
    query = "select count(*) from web.bond_daily_metric where theoretical_price is not null"
    assert conn.execute(query).fetchone() == (0,)
    conn.execute("update core.model_run set is_published = true")
    assert conn.execute(query).fetchone() == (1,)


def test_writer_account_can_value_but_not_change_inputs_or_publish(conn):
    conn.execute("set role valuation_writer")
    try:
        assert run(conn) and run(conn, recompute=True)
        assert len(prices(conn)) == 1
        for statement in (
            "update core.model_run set is_published = true",
            "insert into core.model_run (kind, model_version, git_commit, is_published) values ('valuation', 'x', 'x', true)",
            "update core.credit_spread set spread = 0",
            "select 1 from archive.open_data_snapshot",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(statement)
    finally:
        conn.execute("reset role")
