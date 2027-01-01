"""依 README 的順序，從空的資料庫走到研究結果：存檔、整理、匯入條款與行情、評價、估計。

各步驟都用正式的程式與帳號權限；行情、條款與利差全部是編造的，欄位格式仿照來源。
"""

import csv
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("lightgbm")
psycopg = pytest.importorskip("psycopg")
if "TEST_DATABASE_URL" not in os.environ:
    pytest.skip("需要 TEST_DATABASE_URL", allow_module_level=True)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import archive_open_data as archive  # noqa: E402
import compare_formulas  # noqa: E402
import import_market  # noqa: E402
import import_terms  # noqa: E402
import load_events  # noqa: E402
import load_open_data  # noqa: E402
import run_study  # noqa: E402
import value_bonds  # noqa: E402
from formula import PROVISIONAL  # noqa: E402

ISSUERS = [f"90{i:02}" for i in range(12)]
START = date(2027, 1, 4)
DAYS = [day for day in (START + timedelta(days=i) for i in range(230)) if day.weekday() < 5][:150]
# 前 61 個交易日只用來估計波動度
FIRST = DAYS[60]
EX_DATE = DAYS[90]
ROC = lambda day: f"{day.year - 1911}{day:%m%d}"  # noqa: E731


@pytest.fixture(scope="module")
def database():
    url = os.environ["TEST_DATABASE_URL"]
    assert psycopg.conninfo.conninfo_to_dict(url).get("host") in ("localhost", "127.0.0.1"), "只能用本機的 PostgreSQL"
    test_url = psycopg.conninfo.make_conninfo(url, dbname="end_to_end_test")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("drop database if exists end_to_end_test")
        conn.execute("create database end_to_end_test")
    with psycopg.connect(test_url, autocommit=True) as conn:
        for path in sorted((ROOT / "db/migrations").glob("*.sql")):
            conn.execute(path.read_text(encoding="utf-8"))
    yield test_url
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("drop database end_to_end_test")


def stock_paths():
    rng = np.random.default_rng(1)
    paths = 40 * np.exp(np.cumsum(rng.normal(0, 0.018, (len(DAYS), len(ISSUERS))), axis=0))
    # 第一家公司在 EX_DATE 除息 2 元
    paths[90:, 0] -= 2
    return paths.round(2)


def sources(number, day, prices):
    """某一天各來源的回應。偶數家是上市，奇數家是上櫃。"""
    listed = [(code, price) for i, (code, price) in enumerate(zip(ISSUERS, prices, strict=True)) if i % 2 == 0]
    otc = [(code, price) for i, (code, price) in enumerate(zip(ISSUERS, prices, strict=True)) if i % 2]
    yield "quotes_twse", [
        {"Date": ROC(day), "Code": code, "OpeningPrice": f"{p}", "HighestPrice": f"{p}", "LowestPrice": f"{p}", "ClosingPrice": f"{p}",
         "TradeVolume": "1000"} for code, p in listed]  # fmt: skip
    yield "quotes_tpex", [
        {"Date": ROC(day), "SecuritiesCompanyCode": code, "Open": f"{p}", "High": f"{p}", "Low": f"{p}", "Close": f"{p}", "TradingShares": "1000"}
        for code, p in otc]  # fmt: skip
    month = [d for d in DAYS[: number + 1] if (d.year, d.month) == (day.year, day.month)]
    yield "index_twse", [{"Date": ROC(d), "TAIEXTotalReturnIndex": "1"} for d in month]
    yield "exright_twse", [
        {"Date": ROC(EX_DATE), "Code": ISSUERS[0], "Exdividend": "息", "StockDividendRatio": "", "SubscriptionRatio": "",
         "SubscriptionPricePerShare": "", "CashDividend": "2.0" if number > 80 else ""}]  # fmt: skip
    yield "exnotice_tpex", [
        {"ExRrightsExDividendDate": "1181231", "SecuritiesCompanyCode": ISSUERS[1], "ExRrightsExDividend": "除息", "StockDividendRatio": "0",
         "SubscriptionRatioToNewSharesIssued": "0", "SubscriptionPricePerShare": "0", "CashDividend": "0"}]  # fmt: skip
    if number % 20 == 0:
        columns = load_events.RATE_COLUMNS
        months = [f"2026M{m:02}" for m in range(10, 13)] + [f"2027M{m:02}" for m in range(1, day.month)]
        yield "rates_cbc", [{"月": m, columns[1]: "1.2", columns[2]: "1.3", columns[10]: "1.6"} for m in months]


def once(day):
    yield "cb_issuance", [
        {"Date": f"{day:%Y%m%d}", "IssuerCode": code, "IssuerName": f"測試{code}", "BondCode": f"{code}1", "IssueDate": "20261001",
         "MaturityDate": "20291001", "IssueAmount": "1000000000", "OutstandingAmount": "800000000", "CouponRate": "0.000000",
         "ShortName": f"測試{code}一", "ListingStatus": "2", "Guaranteed": "1" if i % 4 == 0 else "2", "GuaranteeDescription": "",
         "PutOptionDate": f"{DAYS[95 + 20 * (i % 2)]:%Y%m%d}" if i < 6 else "", "PutOptionPrice": "101.0" if i < 6 else "",
         "Currency": "1", "OfferingMethod": "7", "Conversion/ExchangePriceAtIssuance": "42.0",
         "Conversion/ExchangePeriodStartDate": "20270101", "Conversion/ExchangePeriodEndDate": "20291001"}
        for i, code in enumerate(ISSUERS)]  # fmt: skip
    for market, key in (("twse", "公司代號"), ("tpex", "SecuritiesCompanyCode")):
        codes = ISSUERS[0::2] if market == "twse" else ISSUERS[1::2]
        base = [{"出表日期": ROC(day), "年度": "115", "季別": "3", key: code} for code in codes]
        yield f"balance_{market}_ci", [
            row | {"資產總計": "5000000", "負債總計": f"{2000000 + 100000 * i}", "權益總計": f"{3000000 - 100000 * i}",
                   "流動資產": f"{1500000 + 50000 * i}", "流動負債": "900000"} for i, row in enumerate(base)]  # fmt: skip
        yield f"income_{market}_ci", [
            row | {"營業收入": "1000000", "營業利益（損失）": f"{20000 * (i + 1)}", "本期淨利（淨損）": "10000"} for i, row in enumerate(base)]


def role(url, name):
    return psycopg.connect(url, autocommit=True, options=f"-c role={name}")


def write(path, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    return str(path)


def test_the_documented_steps_lead_from_an_empty_database_to_results(database, tmp_path, monkeypatch, capsys):
    prices = stock_paths()
    # 每日存檔。存檔程式本身會檢查最少列數，這裡的公司很少，所以直接呼叫寫入
    datasets = {dataset.name: dataset for dataset in archive.DATASETS}
    with role(database, "open_data_writer") as conn:
        for number, day in enumerate(DAYS):
            now = datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc)
            for name, rows in [*sources(number, day, prices[number]), *(once(day) if number == 0 else ())]:
                raw = json.dumps(rows, ensure_ascii=False).encode()
                small = archive.Dataset(name, "", 1, "x", daily=datasets[name].daily, dated=datasets[name].dated)
                archive.save(conn, small, archive.check(small, raw, now), now)
        assert archive.missing_days(conn, DAYS[-1] + timedelta(days=1)) == []

    # 整理
    with role(database, "open_data_loader") as conn:
        assert load_open_data.run(conn)
    with role(database, "open_data_loader") as conn:
        assert load_events.run(conn)
    with psycopg.connect(database) as conn:
        factors = conn.execute(
            "select count(*), count(adjustment_factor), min(adjustment_factor)::float8 from core.stock_daily_price where stock_id = %s", (ISSUERS[0],)
        ).fetchone()
        assert factors[:2] == (150, 150) and factors[2] == pytest.approx(1 - 2 / prices[89, 0], abs=1e-6)

    # 人工查證的條款：除息的公司調整轉換價
    monkeypatch.setenv("DATABASE_URL", database)
    common = {"announced_date": "", "source_url": "x"}
    terms = [
        {"bond_code": f"{code}1", "maturity_redemption_price": "100", "call_start": "2027-01-01", "call_end": "2029-08-20", "call_trigger_ratio": "1.3",
         "call_trigger_days": "30", "call_price": "100", "conversion_known_through": str(DAYS[-1]), "source_url": "x", "checked_by": "測試"}
        for code in ISSUERS]  # fmt: skip
    changes = [{"bond_code": f"{code}1", "effective_date": "2026-10-01", "price": "42.0", "reason": "issue"} | common for code in ISSUERS]
    changes.append({"bond_code": f"{ISSUERS[0]}1", "effective_date": str(EX_DATE), "price": "40.0", "reason": "dividend"} | common)
    monkeypatch.setattr(sys, "argv", ["x", write(tmp_path / "terms.csv", terms), write(tmp_path / "prices.csv", changes)])
    import_terms.main()

    # 利差：有擔保的不到 1 個百分點
    spreads = [{"bond_code": f"{code}1", "effective_date": "2027-01-04", "spread": "0.005" if i % 4 == 0 else f"{0.015 + 0.001 * i:.3f}",
                "spread_set": "base", "method": "測試"} for i, code in enumerate(ISSUERS)]  # fmt: skip
    monkeypatch.setattr(sys, "argv", ["x", "spreads", write(tmp_path / "spreads.csv", spreads)])
    import_market.main()

    # 評價
    with role(database, "valuation_writer") as conn:
        assert value_bonds.run(conn, FIRST, DAYS[-1], commit="test", volatility_days=60)
        assert conn.execute("select reason, count(*) from core.valuation_skip group by 1").fetchall() == []
        values = conn.execute("select bond_code, trade_date, theoretical_price::float8 from core.valuation order by 1, 2").fetchall()
        assert len(values) == 90 * len(ISSUERS)
        month_ends = conn.execute(
            """select trade_date, count(*) from core.valuation_scenario where stock_change = 0 group by 1 order by 1"""
        ).fetchall()
        # 有擔保的債券也湊滿 9 種組合
        assert {count for _, count in month_ends} == {9 * len(ISSUERS)} and len(month_ends) >= 4

    # 授權行情：市價平均比理論價低 3%
    rng = np.random.default_rng(2)
    level = {f"{code}1": rng.normal(-0.03, 0.02) for code in ISSUERS}
    quotes = []
    for code, day, value in values:
        level[code] = -0.03 + 0.95 * (level[code] + 0.03) + rng.normal(0, 0.004)
        close = round(value * (1 + level[code]), 2)
        idle = rng.random() < 0.15
        lots = int(rng.integers(5, 200))
        quotes.append({
            "bond_code": code, "trade_date": str(day), **dict.fromkeys(("open", "low", "close", "average_price"), "" if idle else close),
            "high": "" if idle else round(close * 1.002, 2), "reference_price": round(value, 2), "volume": 0 if idle else lots,
            "trade_count": 0 if idle else lots // 2, "amount": 0 if idle else round(close * lots * 1000),
        })  # fmt: skip
    monkeypatch.setattr(sys, "argv", ["x", "quotes", write(tmp_path / "quotes.csv", quotes), "--license", "測試"])
    import_market.main()

    # 研究估計
    with psycopg.connect(database, autocommit=True, options="-c role=valuation_writer") as conn:
        run_study.run(conn, train_end=DAYS[110], validation_end=DAYS[125], volatility_days=60, commit="test", final=True)
    printed = capsys.readouterr().out
    with psycopg.connect(database, autocommit=True) as conn:
        found = {(study, variable): (value, low, high) for study, variable, value, low, high in conn.execute(
            "select study, variable, coefficient, low, high from core.regression_estimate")}
        value, low, high = found["平均偏誤", "平均"]
        assert low < -0.03 < high and value == pytest.approx(-0.03, abs=0.015)
        assert conn.execute("select count(*) from core.convergence_estimate where horizon_days = 20 and sample_group in ('stable', 'unstable', 'all')"
                            ).fetchone()[0] >= 1, printed
        assert conn.execute("select count(*) from core.model_comparison").fetchone() == (5,)

    # 用第二個公式重算與重做，再比較兩個公式
    with role(database, "valuation_writer") as conn:
        assert value_bonds.run(conn, FIRST, DAYS[-1], commit="test", volatility_days=60, model=PROVISIONAL)
        run_study.run(conn, train_end=DAYS[110], validation_end=DAYS[125], volatility_days=60, commit="test", final=True, model=PROVISIONAL)
    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", ["x", "--volatility-days", "60"])
    compare_formulas.main()
    comparison = capsys.readouterr().out
    with capsys.disabled():
        print(f"\n以下全部是編造的資料，不是研究結果\n{comparison}")
    assert f"{len(values):,} 筆" in comparison
    assert next(line for line in comparison.splitlines() if "H1 " in line).endswith("方向一致")
    with psycopg.connect(database, autocommit=True) as conn:
        assert conn.execute("select bond_code, trade_date, theoretical_price::float8 from core.valuation where model_run_id = 1 order by 1, 2").fetchall() == values

        # 每次只能發布一個版本。發布後網站看得到理論價，但看不到沒有授權公開的行情與偏誤
        conn.execute("update core.model_run set is_published = true where model_run_id in (select min(model_run_id) from core.model_run group by kind)")
        shown = "select count(theoretical_price), count(close), count(deviation) from web.bond_daily_metric"
        # 人工查證的條款預設不公開，所以調整過轉換價的那一檔，從調整日起不顯示
        assert conn.execute(shown).fetchone() == (len(values) - 60, 0, 0)
        conn.execute("update core.data_source set public_display = true where source_id = 'manual_terms'")
        assert conn.execute(shown).fetchone() == (len(values), 0, 0)
