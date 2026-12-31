"""行情與利差匯入的測試。數字都是編造的。"""

import csv
import os
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import import_market as market  # noqa: E402

QUOTE = {
    "bond_code": "90011", "trade_date": "2027-04-01", "open": "101", "high": "102", "low": "100.5", "close": "101.5",
    "average_price": "101.2", "reference_price": "101.5", "volume": "20", "trade_count": "7", "amount": "2,024,000",
}  # fmt: skip
IDLE = QUOTE | dict.fromkeys(market.PRICES, "") | {"trade_date": "2027-04-02", "volume": "0", "trade_count": "0", "amount": "0"}
SPREAD = {"bond_code": "90011", "effective_date": "2027-04-01", "spread": "0.02", "spread_set": "base", "method": "測試"}


@pytest.fixture
def run(tmp_path, monkeypatch):
    def start(kind, rows, *options):
        path = tmp_path / "rows.csv"
        with open(path, "w", encoding="utf-8-sig", newline="") as file:
            writer = csv.DictWriter(file, rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        monkeypatch.setattr(sys, "argv", ["import_market.py", kind, str(path), *options])
        market.main()

    return start


def test_valid_files_pass(run, capsys):
    run("quotes", [QUOTE, IDLE], "--check")
    run("spreads", [SPREAD, SPREAD | {"spread_set": "low", "spread": "0.01"}], "--check")
    assert capsys.readouterr().out.count("檔案沒有問題：2 列，1 檔債券") == 2


@pytest.mark.parametrize("change, message", [
    ({"close": ""}, "沒有收盤價"),
    ({"volume": "0"}, "沒有成交，卻有"),
    ({"close": "103"}, "close 不在"),
    ({"amount": "2024"}, "單位"),
    ({"volume": "1.5"}, "整數"),
    ({"trade_date": "116/04/01"}, "trade_date"),
    ({"trade_date": "2027-04-04"}, "星期日"),
    ({"close": "0"}, "close"),
])  # fmt: skip
def test_bad_quotes_are_named_with_their_line(run, change, message):
    with pytest.raises(SystemExit, match=message) as error:
        run("quotes", [IDLE, QUOTE | change], "--check")
    assert "第 3 列" in str(error.value) and "沒有寫入" in str(error.value)


@pytest.mark.parametrize("rows, message", [
    ([SPREAD | {"spread": "2"}], "確認單位"),
    ([SPREAD | {"spread_set": "medium"}], "spread_set"),
    ([SPREAD | {"method": ""}], "method"),
    ([SPREAD, SPREAD], "重複"),
    ([SPREAD, SPREAD | {"spread_set": "high", "spread": "0.01"}], "順序"),
])  # fmt: skip
def test_bad_spreads_are_refused(run, rows, message):
    with pytest.raises(SystemExit, match=message):
        run("spreads", rows, "--check")


def test_quotes_need_a_license_note(run, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/none")
    with pytest.raises(SystemExit, match="--license"):
        run("quotes", [QUOTE])


@pytest.fixture
def conn(monkeypatch):
    psycopg = pytest.importorskip("psycopg")
    if "TEST_DATABASE_URL" not in os.environ:
        pytest.skip("需要 TEST_DATABASE_URL")
    url = os.environ["TEST_DATABASE_URL"]
    assert psycopg.conninfo.conninfo_to_dict(url).get("host") in ("localhost", "127.0.0.1"), "只能用本機的 PostgreSQL"
    test_url = psycopg.conninfo.make_conninfo(url, dbname="import_market_test")
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute("drop database if exists import_market_test")
        admin.execute("create database import_market_test")
    with psycopg.connect(test_url, autocommit=True) as conn:
        for path in sorted((ROOT / "db/migrations").glob("*.sql")):
            conn.execute(path.read_text(encoding="utf-8"))
        conn.execute("insert into core.data_source values ('sim', '模擬', '測試', null, '測試', '測試', true)")
        conn.execute("insert into core.stock values ('9001', '測試', 'TWSE', null, 'sim')")
        conn.execute("insert into core.stock_daily_price values ('9001', '2027-04-01', null, null, null, 50, 1, 1, 'sim')")
        conn.execute(
            """insert into core.bond (bond_code, name, stock_id, issue_date, maturity_date, issue_amount, is_secured, source_id)
               values ('90011', '測試一', '9001', '2027-01-04', '2030-01-04', 1e9, false, 'sim')"""
        )
        monkeypatch.setenv("DATABASE_URL", test_url)
        yield conn
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute("drop database import_market_test")


def test_import_can_be_repeated_and_quotes_stay_private(run, conn):
    run("quotes", [QUOTE, IDLE], "--license", "測試授權")
    run("quotes", [QUOTE | {"close": "101"}], "--license", "測試授權到 2028 年")
    rows = conn.execute("select trade_date, close, volume, trade_count, amount, average_price from core.bond_daily_price order by 1").fetchall()
    assert rows == [(date(2027, 4, 1), 101, 20, 7, 2024000, Decimal("101.2")), (date(2027, 4, 2), None, 0, 0, 0, None)]
    assert conn.execute("select license from core.data_source where source_id = %s", (market.QUOTES,)).fetchone() == ("測試授權到 2028 年",)
    assert conn.execute("select close, volume from web.bond_daily_metric where trade_date = '2027-04-01'").fetchall() == [(None, None)]

    run("spreads", [SPREAD, SPREAD | {"spread_set": "high", "spread": "0.03"}])
    run("spreads", [SPREAD | {"spread": "0.025"}])
    assert conn.execute("select spread_set, spread::float8 from core.credit_spread order by 1").fetchall() == [("base", 0.025), ("high", 0.03)]


def test_unknown_bond_or_date_outside_its_life_stops_the_import(run, conn):
    with pytest.raises(SystemExit, match="90012 不在資料庫裡"):
        run("quotes", [QUOTE, QUOTE | {"bond_code": "90012"}], "--license", "測試")
    with pytest.raises(SystemExit, match="1 天不在發行日"):
        run("quotes", [QUOTE, QUOTE | {"trade_date": "2026-04-01"}], "--license", "測試")
    assert conn.execute("select count(*) from core.bond_daily_price").fetchone() == (0,)
