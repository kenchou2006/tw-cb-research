"""研究估計接資料庫的測試。行情與理論價全部是模擬的。"""

import os
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("lightgbm")
psycopg = pytest.importorskip("psycopg")
if "TEST_DATABASE_URL" not in os.environ:
    pytest.skip("需要 TEST_DATABASE_URL", allow_module_level=True)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
sys.path.insert(0, str(ROOT / "pipeline/tests"))
import compare_formulas  # noqa: E402
import run_study  # noqa: E402
from cb_pricing import DefaultModel  # noqa: E402
from test_cb_analysis import market  # noqa: E402

# 一半的債券有賣回日，分在兩個月；資料到 11 月初，前後各有 60 個交易日
PUTS = (date(2027, 7, 15), date(2027, 9, 30))
# 第二個公式的編造理論價一律比主要公式高 1%。它的版本編號比較新，用來確認不會被誤當成主要公式
SECOND, HIGHER = DefaultModel(recovery=0.4, stock_drop=0.3), 1.01
DATES = {"train_end": date(2027, 6, 30), "validation_end": date(2027, 7, 30), "volatility_days": 60, "commit": "test"}


@pytest.fixture(scope="module")
def simulated():
    return market(40, 220, untraded=0.2, seed=11)


@pytest.fixture(scope="module")
def database(simulated):
    url = os.environ["TEST_DATABASE_URL"]
    assert psycopg.conninfo.conninfo_to_dict(url).get("host") in ("localhost", "127.0.0.1"), "只能用本機的 PostgreSQL"
    test_url = psycopg.conninfo.make_conninfo(url, dbname="run_study_test")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("drop database if exists run_study_test")
        conn.execute("create database run_study_test")
    with psycopg.connect(test_url, autocommit=True) as conn:
        for path in sorted((ROOT / "db/migrations").glob("*.sql")):
            conn.execute(path.read_text(encoding="utf-8"))
        fill(conn, simulated)
        conn.execute("analyze")
    yield test_url
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("drop database run_study_test")


def fill(conn, data):
    conn.execute("insert into core.data_source values ('sim', '模擬', '測試', null, '測試', '測試', true)")
    conn.execute(
        """insert into core.model_run (kind, model_version, git_commit, parameters) values
             ('valuation', 'v', 'x', '{"volatility_days": 120}'), ('valuation', 'v', 'x', '{"volatility_days": 60}'),
             ('valuation', 'v', 'x', '{"volatility_days": 60, "volatility_lag": 20}'),
             ('valuation', 'v', 'x', '{"volatility_days": 60, "model": "Ayache-Forsyth-Vetzal", "recovery": 0.4, "stock_drop": 0.3}')"""
    )
    first = data.drop_duplicates("bond_code")
    codes = [(row.bond_code, row.stock_id, i) for i, row in enumerate(first.itertuples())]
    with conn.cursor() as cursor:
        cursor.executemany("insert into core.stock values (%s, '測試', 'TWSE', null, 'sim')", [(s,) for _, s, _ in codes])
        cursor.executemany(
            """insert into core.bond (bond_code, name, stock_id, issue_date, maturity_date, issue_amount, is_secured, source_id,
                 conversion_price_known_through)
               values (%s, '測試', %s, '2026-01-02', '2029-12-31', 1e9, %s, 'sim', '2028-12-31')""",
            [(code, stock, i % 3 == 0) for code, stock, i in codes],
        )
        cursor.executemany("insert into core.conversion_price values (%s, '2026-01-02', 50, null, 'issue', 'sim')", [(c,) for c, _, _ in codes])
        cursor.executemany("insert into core.bond_balance values (%s, '2026-12-31', 8e8, 'sim')", [(c,) for c, _, _ in codes])
        cursor.executemany("insert into core.put_schedule values (%s, %s, 101, 'sim')", [(c, PUTS[i % 4 // 2]) for c, _, i in codes if i % 2])
        cursor.executemany(
            """insert into core.company_financial (stock_id, fiscal_year, fiscal_quarter, published_date, total_assets,
                 total_liabilities, current_assets, current_liabilities, revenue, operating_income, net_income, source_id)
               values (%s, 2026, 3, '2026-11-14', 1e10, %s, 4e9, %s, 5e9, %s, 1e8, 'sim')""",
            [(s, 3e9 + 1e8 * i, 2e9 + 3e7 * i, 1e8 + 1e7 * (i % 7)) for _, s, i in codes],
        )
        cursor.executemany("insert into core.stock_alert values (%s, '2027-03-01', '2027-03-12', '測試', 'sim')", [(s,) for _, s, i in codes if i < 5])
        rows = list(data.itertuples())
        empty = lambda x: None if np.isnan(x) else float(x)  # noqa: E731
        cursor.executemany(
            "insert into core.stock_daily_price values (%s, %s, null, null, null, %s, 1, 1, 'sim')",
            [(r.stock_id, r.trade_date, r.stock_price) for r in rows],
        )
        cursor.executemany(
            """insert into core.bond_daily_price (bond_code, trade_date, high, low, close, reference_price, volume, source_id,
                 average_price, trade_count, amount) values (%s, %s, %s, %s, %s, %s, %s, 'sim', %s, %s, %s)""",
            [(r.bond_code, r.trade_date, empty(r.high), empty(r.low), empty(r.close), float(r.theoretical_price), int(r.volume),
              empty(r.close * 1.001), int(r.volume / 10), empty(r.close * r.volume * 1000)) for r in rows],
        )
        cursor.executemany(
            """insert into core.valuation (model_run_id, bond_code, trade_date, theoretical_price, stock_price, conversion_price,
                 volatility, credit_spread, risk_free_rate, call_condition_met, delta)
               values (%s, %s, %s, %s, %s, 50, %s, %s, 0.015, %s, 0.4)""",
            [(run, r.bond_code, r.trade_date, r.theoretical_price * (HIGHER if run == 4 else 1), r.stock_price, r.volatility, r.credit_spread,
              r.bond_code == "B039") for run in (2, 3, 4) for r in rows],
        )
        days = pd.Series(sorted(set(data["trade_date"])))
        ends = set(days.groupby(pd.to_datetime(days).dt.to_period("M")).max())
        cursor.executemany(
            "insert into core.valuation_scenario values (%s, %s, %s, 0, %s, %s, %s)",
            [(run, r.bond_code, r.trade_date, v / 20, c / 100, r.theoretical_price * (HIGHER if run == 4 else 1) * (1 + 0.01 * v - 0.01 * c))
             for run in (2, 4) for r in rows if r.trade_date in ends for v in (-1, 0, 1) for c in (-1, 0, 1)],
        )  # fmt: skip


@pytest.fixture
def conn(database):
    with psycopg.connect(database, autocommit=True) as conn:
        conn.execute("delete from core.model_run where kind <> 'valuation'")
        yield conn


def run(conn, **options):
    """用正式環境的帳號權限執行。"""
    conn.execute("set role valuation_writer")
    try:
        return run_study.run(conn, **DATES, **options)
    finally:
        conn.execute("reset role")


def test_results_are_stored_but_hidden_until_published(conn):
    runs = run(conn, final=True)
    beta = dict(conn.execute("select sample_group, beta from core.convergence_estimate where horizon_days = 20").fetchall())
    assert {"all", "liquid", "illiquid", "low_spread", "high_spread", "stable", "unstable"} == set(beta)
    # 模擬時每天修正 3% 的偏誤
    assert beta["all"] == pytest.approx(0.97**20 - 1, abs=0.2)
    assert conn.execute("select count(*), count(distinct horizon_days) from core.portfolio_return").fetchone() == (10, 2)
    assert sorted(r[0] for r in conn.execute("select model_name from core.model_comparison")) == sorted(
        ["LightGBM", "LightGBM（沒看過的公司）", "前一日平均", "線性模型", "線性模型（沒看過的公司）"])
    studies = {r[0] for r in conn.execute("select distinct study from core.regression_estimate")}
    assert {"平均偏誤", "影響因素：全部變數", "20 日收斂：不重疊樣本", "20 日收斂：由誰修正", "股債參與程度：週報酬",
            "影響因素：排除處置期間", "60 日收斂：排除處置期間"} <= studies
    # 計畫列出的其他檢驗
    assert {"平均偏誤：依成交頻率", "平均偏誤：換一種樣本或價格", "平均偏誤：月底換一組參數", "影響因素：偏誤的幅度",
            "影響因素：加入不流動性與價內外程度的交乘項", "影響因素：以成交均價計算", "賣回兌現壓力：只看可能被賣回的債券",
            "賣回兌現壓力：不論轉換價值都計入", "賣回日前後：偏誤與對照組的差距", "賣回日前的收斂：速度與賣回兌現壓力",
            "20 日收斂：加入控制變數", "股債參與程度：價外", "股債參與程度：偏誤較低", "股債參與程度（日報酬）：實際減模型",
            "股債參與程度（日報酬）：Delta 的倍數", "報酬與風險：最大回落", "模型比較：線性模型的誤差減 LightGBM 的誤差"} <= studies

    averages = {(study, variable): float(value) for study, variable, value in conn.execute(
        "select study, variable, coefficient from core.regression_estimate where study like '平均偏誤%'")}
    main = averages["平均偏誤", "平均"]
    grid = [value for (study, _), value in averages.items() if study == "平均偏誤：月底換一組參數"]
    assert len(grid) == 9 and min(grid) < max(grid)
    assert averages["平均偏誤：換一種樣本或價格", "以成交均價計算"] == pytest.approx(1.001 * (1 + main) - 1, abs=1e-5)
    # 模擬的參考價等於理論價，把沒有成交當成有價格，偏誤會被稀釋成八成
    assert averages["平均偏誤：換一種樣本或價格", "未成交日改用參考價"] == pytest.approx(0.8 * main, rel=0.1)
    # B039 每天都已達贖回條件，主分析不含它
    assert averages["平均偏誤：換一種樣本或價格", "納入已達贖回條件的日子"] != pytest.approx(main, rel=1e-6)
    explained = conn.execute("select parameters->'explained' from core.model_run where kind = 'study'").fetchone()[0]
    assert 0 <= explained["model_inputs"] <= explained["all"] <= 1

    # 用同樣的理論價模擬固定波動度，結果要和主要檢定相同；60 日的還沒計算，所以略過
    query = "select coefficient from core.regression_estimate where variable = '偏誤' and study = %s"
    fixed = conn.execute(query, ("20 日收斂：波動度固定在期初",)).fetchone()[0]
    assert float(fixed) == pytest.approx(float(beta["all"]))
    assert "60 日收斂：波動度固定在期初" not in studies

    # 基準值加上各項貢獻等於預測值
    worst = conn.execute(
        """select max(abs(p.base_value + c.total - p.predicted_deviation)) from core.deviation_prediction p
           join (select model_run_id, bond_code, trade_date, sum(shap_value) as total from core.deviation_contribution group by 1, 2, 3) c
             using (model_run_id, bond_code, trade_date)"""
    ).fetchone()[0]
    assert worst < 1e-6

    assert conn.execute("select count(*) from web.regression_estimate").fetchone() == (0,)
    conn.execute("update core.model_run set is_published = true where model_run_id = any(%s)", ([2, *runs.values()],))
    for view in ("regression_estimate", "convergence_estimate", "portfolio_return", "model_comparison", "factor_importance"):
        assert conn.execute(f"select count(*) from web.{view}").fetchone()[0] > 0, view
    conn.execute("update core.model_run set is_published = false")


def test_test_period_is_not_touched_before_the_model_is_final(conn, capsys):
    run(conn)
    assert conn.execute("select count(*) from core.model_comparison").fetchone() == (0,)
    assert "--final" in capsys.readouterr().out


def test_put_pressure_matches_the_definition(conn, simulated):
    data, *_ = run_study.load(conn, 2)
    row = data[(data["bond_code"] == "B001") & (data["trade_date"] == date(2027, 3, 1))].iloc[0]
    value = 100 * row["stock_price"] / 50
    assert row["put_pressure"] == pytest.approx(0 if value >= 101 else 8e8 * 1.01 / 4e9)
    assert row["put_pressure_all"] == pytest.approx(8e8 * 1.01 / 4e9)
    assert bool(row["own_put"]) == (value < 101)
    assert row["put_over_working_capital"] == float(value < 101 and 8e8 * 1.01 > 4e9 - (2e9 + 3e7))
    # 沒有賣回日的公司是 0；賣回日過了以後也是 0
    assert (data.loc[data["bond_code"] == "B000", "put_pressure"] == 0).all()
    assert (data.loc[data["trade_date"] > date(2027, 9, 30), "put_pressure"] == 0).all()


def test_missing_valuation_stops_with_an_explanation(conn):
    with pytest.raises(SystemExit, match="理論價"):
        run_study.run(conn, **(DATES | {"volatility_days": 250}))
    with pytest.raises(SystemExit, match="理論價"):
        run_study.run(conn, **(DATES | {"volatility_days": 120}))


def average(conn, study):
    row = conn.execute("select coefficient from core.regression_estimate where model_run_id = %s and study = '平均偏誤'", (study,)).fetchone()
    return float(row[0])


def test_two_formulas_are_estimated_separately_and_compared(conn, capsys):
    main, second = run(conn, final=True)["study"], run(conn, final=True, model=SECOND)["study"]
    used = [conn.execute("select parameters from core.model_run where model_run_id = %s", (study,)).fetchone()[0] for study in (main, second)]
    assert [(p["valuation_run"], p["model"], p.get("recovery"), p.get("stock_drop")) for p in used] == [
        (2, "Tsiveriotis-Fernandes", None, None), (4, "Ayache-Forsyth-Vetzal", 0.4, 0.3)]
    assert average(conn, second) == pytest.approx((1 + average(conn, main)) / HIGHER - 1, abs=1e-6)
    # 第二個公式沒有固定波動度的理論價，要略過，不能拿主要公式的代替
    fixed = "select model_run_id from core.regression_estimate where study = '20 日收斂：波動度固定在期初'"
    assert {row[0] for row in conn.execute(fixed)} == {main}

    # 程式產生的檢定名稱改了，對照表就會找不到
    for study in (main, second):
        found = compare_formulas.estimates(conn, study)
        # 模擬資料裡可能被賣回的公司壓力都相同，迴歸會略過這個變數，所以只有 H2b 沒有結果
        assert [check[3] for check in compare_formulas.CHECKS if check[2:] not in found] == [run_study.LABELS["put_pressure"]]
        assert "賣回兌現壓力：只看可能被賣回的債券" in {name for name, _ in found}

    capsys.readouterr()
    compare_formulas.run(conn, volatility_days=60, spread_set="base", model=SECOND)
    printed = capsys.readouterr().out
    assert "回收率 0.4" in printed and "方向一致" in printed and "尚未估計" not in printed and "筆數不同" not in printed


def test_comparison_uses_only_days_with_the_same_inputs(conn):
    with conn.transaction(force_rollback=True):
        conn.execute("update core.valuation set volatility = volatility + 0.1 where model_run_id = 4 and bond_code = 'B001'")
        conn.execute("delete from core.valuation where model_run_id = 4 and bond_code = 'B002'")
        pairs, counts = compare_formulas.load(conn, 2, 4)
        assert set(pairs["bond_code"]) == {f"B{i:03}" for i in range(40)} - {"B001", "B002"}
        assert counts == {"one_side": 220, "different_inputs": 220}
        assert (pairs["second"] / pairs["main"]).to_numpy() == pytest.approx(HIGHER, abs=1e-5)


def test_comparison_says_what_is_still_missing(conn, capsys):
    compare_formulas.run(conn, volatility_days=60, spread_set="base", model=SECOND)
    assert "尚未估計" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="--model ayache --recovery 0.0 --stock-drop 1.0"):
        compare_formulas.run(conn, volatility_days=60, spread_set="base", model=DefaultModel(0.0, 1.0))
