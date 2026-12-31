"""人工條款匯入的測試。條款都是編造的。"""

import csv
import os
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import import_terms as terms  # noqa: E402

TERM = {
    "bond_code": "90011", "maturity_redemption_price": "101.5", "call_start": "2027-04-01", "call_end": "2029-11-20",
    "call_trigger_ratio": "1.3", "call_trigger_days": "30", "call_price": "100", "conversion_known_through": "2027-12-31",
    "source_url": "https://example.test/90011", "checked_by": "測試",
}  # fmt: skip
PRICE = {"bond_code": "90011", "effective_date": "2027-01-04", "price": "50", "announced_date": "", "reason": "issue", "source_url": "x"}
LATER = PRICE | {"effective_date": "2027-08-01", "price": "48.2", "announced_date": "2027-07-20", "reason": "dividend"}


@pytest.fixture
def files(tmp_path):
    def write(term_rows=(TERM,), price_rows=(PRICE, LATER)):
        paths = tmp_path / "terms.csv", tmp_path / "prices.csv"
        for path, rows in zip(paths, (term_rows, price_rows), strict=True):
            with open(path, "w", encoding="utf-8-sig", newline="") as file:
                writer = csv.DictWriter(file, rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
        return [str(path) for path in paths]

    return write


def check(monkeypatch, paths, *options):
    monkeypatch.setattr(sys, "argv", ["import_terms.py", *paths, *options])
    terms.main()


def test_valid_files_pass(files, monkeypatch, capsys):
    check(monkeypatch, files(), "--check")
    assert "1 檔債券，2 筆轉換價" in capsys.readouterr().out


NO_CALL = dict.fromkeys(terms.CALL_COLUMNS, "")


@pytest.mark.parametrize("term, prices, message", [
    ({"maturity_redemption_price": ""}, [PRICE], "缺少 maturity_redemption_price"),
    ({"maturity_redemption_price": "1.015"}, [PRICE], "確認單位"),
    ({"call_trigger_ratio": "130"}, [PRICE], "確認單位"),
    ({"call_price": ""}, [PRICE], "五欄都填"),
    ({"call_start": "2030-01-01"}, [PRICE], "顛倒"),
    ({"call_start": "116/04/01"}, [PRICE], "call_start"),
    ({"checked_by": ""}, [PRICE], "checked_by"),
    ({}, [LATER], "必須是發行時的"),
    ({}, [PRICE, PRICE | {"effective_date": "2027-02-01"}], "兩筆發行時"),
    ({}, [PRICE, LATER, LATER], "同一天有兩筆"),
    ({"conversion_known_through": "2027-06-30"}, [PRICE, LATER], "晚於核對日"),
    ({}, [PRICE, LATER | {"price": "4.82"}], "超過一倍"),
    ({}, [PRICE, LATER | {"reason": "reset", "price": "55"}], "沒有降低"),
    ({}, [PRICE, LATER | {"announced_date": "2027-08-02"}], "公告日晚於生效日"),
    ({}, [PRICE, LATER | {"reason": "除息"}], "reason"),
    ({}, [PRICE, PRICE | {"bond_code": "90099"}], "沒有條款"),
])  # fmt: skip
def test_mistakes_are_named_and_nothing_is_accepted(files, monkeypatch, term, prices, message):
    with pytest.raises(SystemExit, match=message):
        check(monkeypatch, files([TERM | term], prices), "--check")


def test_every_mistake_is_listed_with_its_line(files, monkeypatch):
    with pytest.raises(SystemExit) as stop:
        check(monkeypatch, files([TERM | {"checked_by": ""}, TERM | {"call_price": "1"}]), "--check")
    assert "第 2 列" in str(stop.value) and "第 3 列" in str(stop.value)


def test_missing_column_is_named(files, monkeypatch):
    with pytest.raises(SystemExit, match="缺少欄位：checked_by"):
        check(monkeypatch, files([{k: v for k, v in TERM.items() if k != "checked_by"}]), "--check")


# ---------------------------------------------------------------- 資料庫


@pytest.fixture(scope="module")
def database():
    psycopg = pytest.importorskip("psycopg")
    url = os.environ["TEST_DATABASE_URL"]
    assert psycopg.conninfo.conninfo_to_dict(url).get("host") in ("localhost", "127.0.0.1"), "只能用本機的 PostgreSQL"
    test_url = psycopg.conninfo.make_conninfo(url, dbname="import_terms_test")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("drop database if exists import_terms_test")
        conn.execute("create database import_terms_test")
    with psycopg.connect(test_url, autocommit=True) as conn:
        for path in sorted((ROOT / "db/migrations").glob("*.sql")):
            conn.execute(path.read_text(encoding="utf-8"))
        conn.execute("insert into core.data_source values ('open', '發行資料', '測試', null, '測試', '測試', true)")
        conn.execute("insert into core.stock values ('9001', '測試', 'TWSE', null, 'open')")
        conn.execute(
            """insert into core.bond (bond_code, name, stock_id, issue_date, maturity_date, issue_amount, is_secured,
                 maturity_redemption_price, conversion_price_known_through, source_id)
               values ('90011', '測試一', '9001', '2027-01-04', '2030-01-04', 1e9, false, null, '2027-01-04', 'open')"""
        )
        conn.execute("insert into core.conversion_price values ('90011', '2027-01-04', 50, null, 'issue', 'open')")
    yield test_url
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("drop database import_terms_test")


def test_import_replaces_the_previous_import(files, monkeypatch, database):
    import psycopg

    monkeypatch.setenv("DATABASE_URL", database)
    check(monkeypatch, files())
    check(monkeypatch, files([TERM | NO_CALL], [PRICE, LATER | {"price": "47"}]))
    with psycopg.connect(database) as conn:
        assert conn.execute("select maturity_redemption_price, call_terms_known, conversion_price_known_through from core.bond").fetchall() == [
            (Decimal("101.5"), True, date(2027, 12, 31))]  # fmt: skip
        assert conn.execute("select 1 from core.call_term").fetchall() == [], "確定沒有贖回條款"
        assert conn.execute("select effective_date, price, source_id from core.conversion_price order by 1").fetchall() == [
            (date(2027, 1, 4), 50, "open"), (date(2027, 8, 1), 47, "manual_terms")]  # fmt: skip


@pytest.mark.parametrize("term, first, message", [
    ({"bond_code": "90099"}, {"bond_code": "90099"}, "不在資料庫"),
    ({}, {"price": "51"}, "發行時轉換價應是 50"),
    ({}, {"effective_date": "2027-01-05"}, "發行日應是 2027-01-04"),
    ({"call_end": "2031-01-01"}, {}, "贖回期間不在"),
])  # fmt: skip
def test_disagreement_with_the_open_data_stops_the_import(files, monkeypatch, database, term, first, message):
    import psycopg

    monkeypatch.setenv("DATABASE_URL", database)
    with psycopg.connect(database) as conn:
        before = conn.execute("select * from core.conversion_price order by 1, 2").fetchall()
    with pytest.raises(SystemExit, match=message):
        check(monkeypatch, files([TERM | term], [PRICE | first]))
    with psycopg.connect(database) as conn:
        assert conn.execute("select * from core.conversion_price order by 1, 2").fetchall() == before
