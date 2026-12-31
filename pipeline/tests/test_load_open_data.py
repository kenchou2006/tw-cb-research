"""轉換程式的測試。資料是仿照來源格式編造的，不含真實行情。"""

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
import load_open_data as load  # noqa: E402

MIGRATIONS = ["0001_init.sql", "0002_open_data_archive.sql", "0003_open_data_in_core.sql"]


def cb(code="90011", **changes):
    return {
        "Date": "20261230", "IssuerCode": code[:4], "IssuerName": f"測試{code[:4]}", "BondCode": code,
        "IssueDate": "20250601", "MaturityDate": "20980601", "IssueAmount": "1000000000",
        "OutstandingAmount": "800000000", "CouponRate": "0.000000", "ShortName": f"測試{code}", "ListingStatus": "2",
        "Guaranteed": "2", "GuaranteeDescription": "", "PutOptionDate": "20970601", "PutOptionPrice": "101.0000",
        "Currency": "1", "OfferingMethod": "7", "Conversion/ExchangePriceAtIssuance": "50.0000",
        "Conversion/ExchangePeriodStartDate": "20250902", "Conversion/ExchangePeriodEndDate": "20980601",
    } | changes  # fmt: skip


def twse(code="9001", close="40.00", day="1151230", **changes):
    return {"Date": day, "Code": code, "OpeningPrice": close, "HighestPrice": close, "LowestPrice": close,
            "ClosingPrice": close, "TradeVolume": "1000"} | changes


def tpex(code="9002", close="20.00", day="1151230"):
    return {"Date": day, "SecuritiesCompanyCode": code, "Open": close, "High": close, "Low": close, "Close": close,
            "TradingShares": "1000"}


def balance(code="9001", assets="200.00", liabilities="80.00", equity="120.00", quarter="3"):
    return {"出表日期": "1151231", "年度": "115", "季別": quarter, "公司代號": code, "資產總計": assets,
            "負債總計": liabilities, "權益總計": equity, "流動資產": "60.00", "流動負債": "30.00"}


def income(code="9001", quarter="3", net="9.00"):
    return {"出表日期": "1151231", "年度": "115", "季別": quarter, "公司代號": code, "營業收入": "100.00",
            "營業利益（損失）": "12.00", "本期淨利（淨損）": net}


@pytest.fixture(scope="module")
def database():
    url = os.environ["TEST_DATABASE_URL"]
    info = psycopg.conninfo.conninfo_to_dict(url)
    assert info.get("host") in ("localhost", "127.0.0.1"), "測試會建立與刪除資料庫，只能用本機的 PostgreSQL"
    test_url = psycopg.conninfo.make_conninfo(url, dbname="load_open_data_test")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("drop database if exists load_open_data_test")
        conn.execute("create database load_open_data_test")
    with psycopg.connect(test_url, autocommit=True) as conn:
        for name in MIGRATIONS:
            conn.execute((ROOT / "db/migrations" / name).read_text(encoding="utf-8"))
    yield test_url
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("drop database load_open_data_test")


class Database:
    def __init__(self, url):
        self.url = url

    def archive(self, dataset, day, rows, revision=1, fetched=None):
        with psycopg.connect(self.url) as conn:
            conn.execute(
                """insert into archive.open_data_snapshot
                     (dataset, data_date, revision, fetched_at, row_count, content_sha256, url, body)
                   values (%s, %s, %s, %s, %s, 'x', 'x', %s)""",
                (dataset, day, revision, fetched or datetime(2026, 12, 31, tzinfo=timezone.utc), len(rows),
                 json.dumps(rows, ensure_ascii=False)))

    def load(self, **options):
        """用正式環境的帳號權限執行。"""
        with psycopg.connect(self.url, autocommit=True, options="-c role=open_data_loader") as conn:
            return load.run(conn, **options)

    def query(self, text):
        with psycopg.connect(self.url) as conn:
            return conn.execute(text).fetchall()


@pytest.fixture
def db(database):
    with psycopg.connect(database, autocommit=True) as conn:
        conn.execute("truncate core.data_source, archive.open_data_snapshot cascade")
    return Database(database)


DAY = date(2026, 12, 30)


def archive_basics(db, bonds=None):
    db.archive("quotes_twse", DAY, [twse(), twse("9999")])
    db.archive("quotes_tpex", DAY, [tpex()])
    db.archive("cb_issuance", DAY, bonds or [cb(), cb("90021")])


def test_full_load(db):
    archive_basics(db, [cb(), cb("90021", Guaranteed="1", GuaranteeDescription="測試銀行"),
                        cb("YZ01AA", OfferingMethod="8", ListingStatus="5")])
    db.archive("balance_twse_ci", DAY, [balance(), balance("9999")])
    db.archive("income_twse_ci", DAY, [income()])
    assert db.load()
    assert db.query("select bond_code, market, is_secured, guarantor, outstanding_amount, next_put_price, issue_conversion_price,"
                    " maturity_redemption_price from web.bond order by 1") == [
        ("90011", "TWSE", False, None, 800000000, Decimal("101.0000"), Decimal("50.0000"), None),
        ("90021", "TPEX", True, "測試銀行", 800000000, Decimal("101.0000"), Decimal("50.0000"), None)]
    # 只存發行公司的股價，不存全市場
    assert db.query("select stock_id, close from core.stock_daily_price order by 1") == [("9001", 40), ("9002", 20)]
    # 財報由仟元換算成元
    assert db.query("select stock_id, total_assets, net_income from core.company_financial") == [("9001", 200000, 9000)]
    assert db.query("select bond_code, event_type, start_date from web.bond_event where bond_code = '90011' order by 3") == [
        ("90011", "listing", date(2025, 6, 1)), ("90011", "put", date(2097, 6, 1)), ("90011", "maturity", date(2098, 6, 1))]


def test_unknown_values_stay_empty(db):
    """沒有可轉債行情與轉換價調整紀錄時，不能算出轉換價值、溢價率或還原股價。"""
    archive_basics(db)
    db.load()
    assert db.query("select stock_close, volume, close, conversion_price, conversion_value, conversion_premium,"
                    " stock_adjusted_close from web.bond_daily_metric where bond_code = '90011'") == [
        (Decimal("40.0000"), None, None, None, None, None, None)]


def test_second_run_does_nothing_and_all_is_repeatable(db):
    archive_basics(db)
    db.load()
    tables = ["bond", "bond_balance", "conversion_price", "put_schedule", "stock_daily_price"]
    before = [db.query(f"select * from core.{table} order by 1, 2") for table in tables]
    runs = db.query("select count(*) from core.ingest_run")
    assert db.load()
    assert db.query("select count(*) from core.ingest_run") == runs
    assert db.load(everything=True)
    assert [db.query(f"select * from core.{table} order by 1, 2") for table in tables] == before


def test_missing_bond_becomes_delisted_and_can_return(db):
    archive_basics(db)
    db.load()
    later = DAY + timedelta(days=7)
    db.archive("cb_issuance", later, [cb()])
    assert db.load()
    assert db.query("select bond_code, delisted_date, delist_reason from core.bond order by 1") == [
        ("90011", None, None), ("90021", later, None)]
    # 下櫃後不再有賣回與到期事件
    assert db.query("select event_type from web.bond_event where bond_code = '90021' order by start_date") == [
        ("listing",), ("delisting",)]
    db.archive("cb_issuance", later + timedelta(days=1), [cb(), cb("90021")])
    db.load()
    assert db.query("select count(*) from core.bond where delisted_date is not null") == [(0,)]


def test_incomplete_source_is_not_treated_as_delisting(db):
    archive_basics(db, [cb(f"9001{i}") for i in range(1, 10)])
    db.load()
    db.archive("cb_issuance", DAY + timedelta(days=1), [cb("90011")])
    assert not db.load()
    assert db.query("select count(*) from core.bond where delisted_date is not null") == [(0,)]
    assert db.query("select count(*) from core.ingest_run where status = 'failed'") == [(1,)]


def test_bad_archive_does_not_block_later_days(db):
    """壞的存檔記為失敗並跳過；當次執行回報失敗，下一次就恢復正常。"""
    codes = [f"9001{i}" for i in range(1, 10)]
    archive_basics(db, [cb(code) for code in codes])
    db.load()
    one, two = DAY + timedelta(days=1), DAY + timedelta(days=2)
    db.archive("cb_issuance", one, [cb("90011")])
    db.archive("cb_issuance", two, [cb(code, OutstandingAmount="700000000") for code in codes])
    db.archive("quotes_twse", one, [{"Date": "1151231", "Code": "9001"}])  # 欄位改名
    db.archive("quotes_tpex", one, [tpex("9001", day="1151231", close="33.00")])
    db.archive("quotes_twse", two, [twse(day="1160101", close="42.00")])
    db.archive("balance_twse_ci", one, [{"公司代號": "9001", "年度": "115", "季別": "3"}])
    db.archive("balance_twse_ci", two, [balance()])
    assert not db.load()
    assert db.query("select data_date, count(*) from core.ingest_run where status = 'failed' group by 1") == [(one, 3)]
    assert db.query("select distinct outstanding_amount from web.bond") == [(700000000,)]
    assert db.query("select close from core.stock_daily_price where stock_id = '9001' order by trade_date") == [(40,), (33,), (42,)]
    assert db.query("select total_assets from core.company_financial") == [(200000,)]
    assert db.load()


def test_connection_problem_is_retried(db, monkeypatch):
    """不是內容造成的錯誤不能記為失敗，否則那一天不會再匯入。"""
    archive_basics(db)

    def broken(*args):
        raise psycopg.OperationalError("連線中斷")
    with monkeypatch.context() as patch:
        patch.setattr(load, "save_bonds", broken)
        with pytest.raises(psycopg.OperationalError):
            db.load()
    assert db.load()
    assert db.query("select count(*) from core.bond") == [(2,)]


def test_exchangeable_bonds_are_skipped(db, capsys):
    archive_basics(db, [cb(), cb("140201", ShortName="已知E1永"), cb("90022", ShortName="新案E2")])
    assert db.load()
    assert db.query("select bond_code from core.bond") == [("90011",)]
    output = capsys.readouterr().out
    assert "90022 新案E2 疑似交換公司債" in output and "140201" not in output


def test_new_issuer_gets_earlier_quotes_and_reports(db):
    archive_basics(db, [cb()])
    db.archive("balance_tpex_ci", DAY, [balance("9002")])
    db.load()
    db.archive("cb_issuance", DAY + timedelta(days=1), [cb(), cb("90021")])
    db.load()
    assert db.query("select stock_id from core.stock_daily_price order by 1") == [("9001",), ("9002",)]
    assert db.query("select stock_id from core.company_financial") == [("9002",)]


def test_put_date_follows_latest_source(db):
    archive_basics(db)
    db.load()
    db.archive("cb_issuance", DAY + timedelta(days=1), [cb(PutOptionDate="20970701"), cb("90021", PutOptionDate="")])
    db.load()
    assert db.query("select bond_code, put_date from core.put_schedule") == [("90011", date(2097, 7, 1))]


def test_put_date_without_price_is_kept(db):
    archive_basics(db, [cb(PutOptionPrice="0.0000")])
    db.load()
    assert db.query("select next_put_date, next_put_price from web.bond") == [(date(2097, 6, 1), None)]
    assert db.query("select note from web.bond_event where event_type = 'put'") == [(None,)]


def test_corrected_quote_replaces_old_value(db):
    archive_basics(db)
    db.load()
    db.archive("quotes_twse", DAY, [twse(close="41.00")], revision=2)
    db.load()
    assert db.query("select close from core.stock_daily_price where stock_id = '9001'") == [(41,)]


def test_report_date_is_when_the_numbers_were_first_seen(db):
    archive_basics(db)
    db.archive("balance_twse_ci", DAY, [balance()], fetched=datetime(2026, 12, 30, 17, tzinfo=timezone.utc))
    db.archive("income_twse_ci", DAY, [income()], fetched=datetime(2026, 12, 30, 17, tzinfo=timezone.utc))
    db.load()
    published = "select published_date, net_income from core.company_financial"
    assert db.query(published) == [(date(2026, 12, 31), 9000)]  # 臺灣時間
    # 內容相同時日期不變；數字更正時改用更正版的日期
    db.archive("balance_twse_ci", date(2027, 1, 5), [balance()], fetched=datetime(2027, 1, 5, tzinfo=timezone.utc))
    db.load()
    assert db.query(published) == [(date(2026, 12, 31), 9000)]
    db.archive("income_twse_ci", date(2027, 1, 9), [income(net="8.00")], fetched=datetime(2027, 1, 9, tzinfo=timezone.utc))
    db.load()
    assert db.query(published) == [(date(2027, 1, 9), 8000)]


def test_changed_format_fails_without_partial_data(db):
    archive_basics(db, [{key: value for key, value in cb().items() if key != "IssueAmount"}])
    db.archive("balance_twse_ci", DAY, [balance()])
    assert not db.load()
    assert db.query("select count(*) from core.bond") == [(0,)]


def test_loader_cannot_change_archive(db):
    archive_basics(db)
    with psycopg.connect(db.url, options="-c role=open_data_loader") as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("delete from archive.open_data_snapshot")


def test_web_reader_cannot_read_core(db):
    with psycopg.connect(db.url, autocommit=True, options="-c role=web_reader") as conn:
        conn.execute("select * from web.bond")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("select * from core.bond")


@pytest.mark.parametrize("changes, reason", [
    ({"IssueDate": ""}, "發行日"),
    ({"MaturityDate": "20250601"}, "到期日"),
    ({"OutstandingAmount": "2000000000"}, "餘額"),
    ({"Currency": "2"}, "幣別"),
    ({"Guaranteed": "3"}, "擔保"),
    ({"IssueAmount": "abc"}, "不是數字"),
])  # fmt: skip
def test_bad_bond(changes, reason):
    with pytest.raises(load.BadRow, match=reason):
        load.parse_bond(cb(**changes))


@pytest.mark.parametrize("text, expected", [("1,234.5", Decimal("1234.5")), ("----", None), ("", None), ("-5", Decimal(-5)), ("0", 0)])
def test_number(text, expected):
    assert load.number({"a": text}, "a") == expected


def test_untraded_stock_has_no_price():
    quote = load.parse_quote(tpex(close="----") | {"TradingShares": "0"})
    assert (quote.close, quote.volume) == (None, 0)


def test_balance_must_add_up():
    with pytest.raises(load.BadRow, match="資產"):
        load.parse_balance(balance(equity="100.00"))


def test_misaligned_industries_have_no_revenue():
    values = load.parse_income(income(), "ins")
    assert (values["revenue"], values["operating_income"], values["net_income"]) == (None, None, 9000)
