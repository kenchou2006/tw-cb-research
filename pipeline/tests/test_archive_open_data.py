import gzip
import http.client
import json
import os
import sys
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import archive_open_data as a  # noqa: E402
import import_saved as importer  # noqa: E402

NOW = datetime(2026, 12, 31, 0, 17, tzinfo=timezone.utc)
QUOTES = a.Dataset("quotes", "行情", 1, "https://example.test/q", daily=True, min_rows=1)
REPORT = a.Dataset("report", "財報", 2, "https://example.test/r")
CUSTODY = a.Dataset("custody", "集保", 3, "https://example.test/c", csv=True, month_key="資料年月")


def body(day, *values, key="Date"):
    return json.dumps([{key: day, "公司代號": str(i), "值": v} for i, v in enumerate(values)],
                      ensure_ascii=False).encode()


@pytest.fixture(scope="session")
def database():
    """在測試用的 PostgreSQL 建立資料表；用每日工作的帳號權限執行測試。"""
    url = os.environ["TEST_DATABASE_URL"]
    host = psycopg.conninfo.conninfo_to_dict(url).get("host")
    assert host in ("localhost", "127.0.0.1"), "測試會清空存檔，只能用本機資料庫"
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("drop schema if exists archive cascade")
        conn.execute((ROOT / "db/migrations/0002_open_data_archive.sql").read_text(encoding="utf-8"))
    return url


@pytest.fixture
def connect(database):
    with psycopg.connect(database, autocommit=True) as conn:
        conn.execute("truncate archive.open_data_snapshot")

    def open_connection():
        return psycopg.connect(database, options="-c role=open_data_writer")
    return open_connection


@pytest.fixture
def save(connect):
    def run(dataset, raw):
        with connect() as conn:
            return a.save(conn, dataset, a.check(dataset, raw, NOW), NOW)
    return run


def rows(connect, columns):
    with connect() as conn:
        return conn.execute(f"select {columns} from archive.open_data_snapshot order by snapshot_id").fetchall()


def test_database_without_tables_is_explained_before_fetching(database, connect, monkeypatch, capsys):
    assert a.database_problem(connect) is None
    # 帳號建立過，但這個 database 沒有資料表
    other = psycopg.conninfo.make_conninfo(database, dbname="template1")
    assert "另一個 database" in a.database_problem(lambda: psycopg.connect(other))

    monkeypatch.setenv("DATABASE_URL", other)
    monkeypatch.setattr(sys, "argv", ["archive_open_data.py"])
    monkeypatch.setattr(a, "run", lambda *args: pytest.fail("不應該去抓來源"))
    with pytest.raises(SystemExit) as stopped:
        a.main()
    assert stopped.value.code == 1
    assert capsys.readouterr().out.startswith("::error::資料表不在")


def test_account_without_permission_is_explained(database, connect):
    with psycopg.connect(database, autocommit=True) as conn:
        conn.execute("drop role if exists archive_test_stranger")
        conn.execute("create role archive_test_stranger")
    try:
        assert "open_data_writer" in a.database_problem(lambda: psycopg.connect(database, options="-c role=archive_test_stranger"))
    finally:
        with psycopg.connect(database, autocommit=True) as conn:
            conn.execute("drop role archive_test_stranger")


def test_temporary_connection_failure_does_not_stop_the_archive(capsys):
    def fails():
        raise psycopg.OperationalError("host=secret.example.test")
    assert a.database_problem(fails) is None
    assert "secret" not in capsys.readouterr().out


@pytest.mark.parametrize("text, expected", [
    ("1151230", date(2026, 12, 30)),
    ("0991230", date(2010, 12, 30)),
    ("20261231", date(2026, 12, 31)),
])
def test_parses_roc_and_western_dates(text, expected):
    assert a.parse_date(text) == expected


@pytest.mark.parametrize("text", ["", "115", "1151332", "2026-12-31"])
def test_rejects_unknown_date_formats(text):
    with pytest.raises(a.BadData):
        a.parse_date(text)


def test_saves_the_original_text_and_its_dates(connect, save):
    raw = body("1151230", "9.88")
    assert save(QUOTES, raw) == "saved"
    assert rows(connect, "dataset, data_date, revision, fetched_at, row_count, url, body::text") == [
        ("quotes", date(2026, 12, 30), 1, NOW, 1, QUOTES.url, raw.decode())]


def test_byte_order_mark_is_accepted(connect, save):
    raw = body("1151230", "1")
    assert save(QUOTES, b"\xef\xbb\xbf" + raw) == "saved"
    assert rows(connect, "body::text") == [(raw.decode(),)]


def test_same_trading_day_is_not_saved_twice(connect, save):
    save(QUOTES, body("1151230", "1", "2"))
    reordered = json.dumps(json.loads(body("1151230", "1", "2"))[::-1]).encode()
    assert save(QUOTES, reordered) == "unchanged"
    assert len(rows(connect, "1")) == 1


def test_corrected_trading_day_keeps_both_versions(connect, save):
    save(QUOTES, body("1151230", "1"))
    assert save(QUOTES, body("1151230", "2")) == "saved"
    assert rows(connect, "data_date, revision") == [(date(2026, 12, 30), 1), (date(2026, 12, 30), 2)]


def test_new_trading_day_is_saved_even_when_values_match(save):
    save(QUOTES, body("1151229", "1"))
    assert save(QUOTES, body("1151230", "1")) == "saved"


def test_previous_trading_day_served_again_is_not_a_correction(save):
    save(QUOTES, body("1151229", "1"))
    save(QUOTES, body("1151230", "2"))
    assert save(QUOTES, body("1151229", "1")) == "unchanged"


def test_report_with_only_a_new_print_date_is_not_saved(save):
    save(REPORT, body("1151230", "1", key="出表日期"))
    assert save(REPORT, body("1151231", "1", key="出表日期")) == "unchanged"
    assert save(REPORT, body("1160101", "9", key="出表日期")) == "saved"


def test_datasets_do_not_affect_each_other(save):
    save(QUOTES, body("1151230", "1"))
    assert save(REPORT, body("1151230", "1")) == "saved"


def test_writer_cannot_change_or_delete_history(connect, save):
    save(QUOTES, body("1151230", "1"))
    for statement in ("delete from archive.open_data_snapshot", "update archive.open_data_snapshot set url = ''"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), connect() as conn:
            conn.execute(statement)


def test_event_lists_are_dated_by_the_day_they_were_seen(connect, save):
    """除權息預告的日期是未來的除息日，不是資料日期。NOW 是臺灣時間 12 月 31 日早上。"""
    events = a.Dataset("events", "預告", 3, "https://example.test/e", dated=False)
    first, second = body("1160107", "0.5"), body("1160108", "0.5")
    assert save(events, first) == "saved"
    assert save(events, first) == "unchanged"
    assert save(events, second) == "saved", "只有事件日期改變也是新內容"
    assert rows(connect, "data_date, revision") == [(date(2026, 12, 31), 1), (date(2026, 12, 31), 2)]


def test_event_list_may_be_empty_or_have_no_date():
    events = a.Dataset("events", "預告", 3, "https://example.test/e", dated=False)
    assert a.check(events, b"[]", NOW) is None
    late = datetime(2026, 12, 31, 16, 30, tzinfo=timezone.utc)
    assert a.check(events, '[{"股票代號": "1"}]'.encode(), late).data_date == date(2027, 1, 1)


def month(*rows):
    lines = ["資料年月,可轉換公司債代號,本月底保管張數,集保股東戶數", *(",".join(row) for row in rows)]
    return b"\xef\xbb\xbf" + "\r\n".join(lines).encode()


NOVEMBER = month(("11511", "99589", "15000", "87"), ("11511", "99588", "150", "11"))


@pytest.mark.parametrize("text, expected", [
    ("11511", date(2026, 11, 30)), ("11512", date(2026, 12, 31)), ("11702", date(2028, 2, 29)), ("202611", date(2026, 11, 30))])
def test_month_is_dated_by_its_last_day(text, expected):
    assert a.parse_month(text) == expected


@pytest.mark.parametrize("text", ["", "11513", "1151130", "115/11"])
def test_rejects_unknown_month_formats(text):
    with pytest.raises(a.BadData):
        a.parse_month(text)


def test_each_month_is_saved_once_and_corrections_are_kept(connect, save):
    assert save(CUSTODY, NOVEMBER) == "saved"
    assert save(CUSTODY, NOVEMBER) == "unchanged", "來源延後更新時仍是上個月的內容"
    assert save(CUSTODY, month(("11511", "99589", "15000", "88"))) == "saved"
    assert save(CUSTODY, month(("11512", "99589", "15000", "88"))) == "saved", "數字相同也是新的月份"
    assert rows(connect, "data_date, revision") == [
        (date(2026, 11, 30), 1), (date(2026, 11, 30), 2), (date(2026, 12, 31), 1)]


def test_custody_source_reads_the_published_columns():
    """欄位與第一列照 2026 年 11 月的來源檔。"""
    source = next(d for d in a.DATASETS if d.name == "cb_custody")
    raw = ("資料年月,可轉換公司債代號,可轉換公司債名稱,本月底保管張數,前月底保管張數,增減數額,增減百分比,發行張數,集保股東戶數\r\n"
           "11511,99589,世紀鋼九,15000,0,15000,100.00,15000,87\r\n").encode()
    found = a.check(replace(source, min_rows=1), raw, NOW)
    assert (found.data_date, found.row_count) == (date(2026, 11, 30), 1)
    assert json.loads(found.text)[0]["集保股東戶數"] == "87"
    with pytest.raises(a.BadData, match="預期至少"):
        a.check(source, raw, NOW)


def test_monthly_source_may_be_late_but_not_stopped():
    late = datetime(2027, 1, 15, tzinfo=timezone.utc)
    assert a.check(CUSTODY, NOVEMBER, late).row_count == 2
    with pytest.raises(a.BadData, match="2026-11-30"):
        a.check(CUSTODY, NOVEMBER, datetime(2027, 2, 1, tzinfo=timezone.utc))


@pytest.mark.parametrize("raw", [
    month(("11511", "99589", "1", "1"), ("11512", "99588", "1", "1")),
    NOVEMBER.replace("資料年月".encode(), "年月".encode()),
])
def test_unusable_month_is_rejected(raw):
    with pytest.raises(a.BadData):
        a.check(CUSTODY, raw, NOW)


def test_blank_placeholder_row_counts_as_empty():
    raw = json.dumps([{"Date": "1100616", "公司代號": ""}]).encode()
    assert a.check(REPORT, raw, NOW) is None


@pytest.mark.parametrize("raw", [
    b"<html>blocked</html>",
    b'{"error": 1}',
    b"[1]",
    b"[]",
    b'[{"Date": "1151230", "x": ""}]',
    b'[{"x": "1"}]',
])
def test_unusable_quotes_are_rejected(raw):
    with pytest.raises(a.BadData):
        a.check(QUOTES, raw, NOW)


def test_quotes_that_stopped_updating_are_reported():
    with pytest.raises(a.BadData, match="2026-12-01"):
        a.check(QUOTES, body("1151201", "1"), NOW)


def test_one_failed_source_does_not_stop_the_others(connect):
    def fetch(url):
        if url == QUOTES.url:
            raise OSError("連線中斷")
        return body("1151230", "1")
    results = a.run([QUOTES, REPORT], connect, fetch, NOW)
    assert results["quotes"].startswith("failed") and "連線中斷" in results["quotes"]
    assert results["report"] == "saved"
    assert rows(connect, "dataset") == [("report",)]


def test_unreachable_source_is_tried_again_after_the_others(connect):
    calls = []

    def fetch(url):
        calls.append(url)
        if calls == [QUOTES.url]:
            raise OSError("525")
        return body("1151230", "1")
    assert a.run([QUOTES, REPORT], connect, fetch, NOW) == {"quotes": "saved", "report": "saved"}
    assert calls == [QUOTES.url, REPORT.url, QUOTES.url]


def test_unusable_content_is_not_requested_again():
    calls = []

    def fetch(url):
        calls.append(url)
        return b"<html>"
    assert a.run([QUOTES], None, fetch, NOW)["quotes"].startswith("failed")
    assert len(calls) == 1


def test_no_waiting_once_out_of_patience():
    def open_url(url):
        raise OSError("down")
    with pytest.raises(OSError):
        a.fetch("u", open_url, lambda seconds: pytest.fail("不應該等待"), patient=False)


def test_unreachable_database_is_reported_per_source():
    def connect():
        raise psycopg.OperationalError("connection to ep-secret-host failed")
    results = a.run([QUOTES, REPORT], connect, lambda url: body("1151230", "1"), NOW)
    assert all(r.startswith("failed") and "OperationalError" in r for r in results.values())
    assert "ep-secret-host" not in str(results)  # Actions 的紀錄是公開的


def test_trial_run_checks_without_a_database():
    results = a.run([QUOTES, REPORT], None, lambda url: body("1151230", "1", "2"), NOW)
    assert results == {"quotes": "ok (2 rows)", "report": "ok (2 rows)"}


def test_warns_before_the_database_is_full(connect, monkeypatch, capsys):
    a.report_size(connect)
    assert "資料庫大小" in (normal := capsys.readouterr().out) and "::warning::" not in normal
    monkeypatch.setattr(a, "STORAGE_LIMIT_MB", 1)
    a.report_size(connect)
    assert "::warning::資料庫已用" in capsys.readouterr().out


def test_unknown_database_size_does_not_fail_the_archive(capsys):
    def connect():
        raise psycopg.OperationalError("connection to ep-secret-host failed")
    a.report_size(connect)
    out = capsys.readouterr().out
    assert "::warning::" in out and "ep-secret-host" not in out


@pytest.mark.parametrize("error", [OSError("525"), http.client.IncompleteRead(b"par")])
def test_fetch_retries_then_succeeds(error):
    answers = [error, b"ok"]
    waits = []

    def open_url(url):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    assert a.fetch("u", open_url, waits.append) == b"ok"
    assert len(waits) == 1


def test_fetch_gives_up_after_five_attempts():
    calls = []

    def open_url(url):
        calls.append(url)
        raise OSError("down")
    with pytest.raises(OSError):
        a.fetch("u", open_url, lambda s: None)
    assert len(calls) == 5


def test_dataset_names_and_urls_are_unique():
    assert len({d.name for d in a.DATASETS}) == len({d.url for d in a.DATASETS}) == len(a.DATASETS)


def test_missing_database_url_stops_before_fetching(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(sys, "argv", ["archive_open_data.py"])
    monkeypatch.setattr(a, "fetch", lambda url: pytest.fail("不應該抓取"))
    with pytest.raises(SystemExit, match="OPEN_DATA_DATABASE_URL"):
        a.main()


# ---------------------------------------------------------------- 匯入先前保存的檔案


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(importer, "BY_NAME", {"quotes": QUOTES, "report": REPORT})
    lines = []
    for dataset, day, raw in ((QUOTES, "2026-12-30", body("1151230", "1")), (REPORT, "2026-12-31", body("1151231", "甲"))):
        found = a.check(dataset, raw, NOW)
        (tmp_path / f"{dataset.name}_{day}.json.gz").write_bytes(gzip.compress(raw))
        lines.append(json.dumps({"dataset": dataset.name, "data_date": day, "fetched_at": "2026-12-31T06:18:17Z",
                                 "row_count": found.row_count, "content_sha256": found.content_sha256}))
    (tmp_path / "manifest.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return tmp_path


def test_saved_files_keep_their_fetch_time_and_are_imported_once(folder, connect):
    for expected in ({"quotes": "saved", "report": "saved"}, {"quotes": "已有，略過", "report": "已有，略過"}):
        with connect() as conn:
            assert importer.run(conn, importer.read(folder)) == expected
    fetched = datetime(2026, 12, 31, 6, 18, 17, tzinfo=timezone.utc)
    assert rows(connect, "dataset, data_date, fetched_at") == [
        ("quotes", date(2026, 12, 30), fetched), ("report", date(2026, 12, 31), fetched)]


def test_old_report_does_not_replace_a_newer_one_but_missing_quotes_are_added(folder, connect, save):
    save(QUOTES, body("1151231", "2"))
    save(REPORT, body("1160104", "乙"))
    with connect() as conn:
        assert importer.run(conn, importer.read(folder)) == {"quotes": "saved", "report": "已有，略過"}


def test_saved_month_is_added_even_after_the_next_month_arrived(tmp_path, connect, save, monkeypatch):
    """資料庫比較晚才設定好時，先前保存的月份仍要補得進去。"""
    monkeypatch.setattr(importer, "BY_NAME", {"custody": CUSTODY})
    raw = a.csv_to_json(NOVEMBER)
    found = a.check(CUSTODY, NOVEMBER, NOW)
    (tmp_path / "custody_2026-11-30.csv.gz").write_bytes(gzip.compress(NOVEMBER))
    (tmp_path / "manifest.jsonl").write_text(json.dumps({
        "dataset": "custody", "data_date": "2026-11-30", "fetched_at": "2026-12-31T08:30:00Z",
        "row_count": found.row_count, "content_sha256": found.content_sha256}), encoding="utf-8")
    save(CUSTODY, month(("11512", "99589", "15000", "88")))
    for expected in ("saved", "已有，略過"):
        with connect() as conn:
            assert importer.run(conn, importer.read(tmp_path)) == {"custody": expected}
    assert rows(connect, "body::text")[-1] == (raw.decode(),)


def test_changed_file_is_refused(folder):
    (folder / "quotes_2026-12-30.json.gz").write_bytes(gzip.compress(body("1151230", "9")))
    with pytest.raises(a.BadData, match="不符"):
        importer.read(folder)


# ---------------------------------------------------------------- 漏掉的交易日


def index(*days):
    return json.dumps([{"Date": day, "TPExTotalReturnIndex": "1"} for day in days]).encode()


@pytest.fixture
def store(connect):
    """以正式的資料名稱存一份。"""
    def run(name, raw, now=NOW):
        dataset = a.Dataset(name, "", 1, "https://example.test/x", daily=name.startswith("quotes"), dated=name.startswith("quotes"))
        with connect() as conn:
            return a.save(conn, dataset, a.check(dataset, raw, now), now)
    return run


def missing(connect, today):
    with connect() as conn:
        return a.missing_days(conn, today)


def test_missed_trading_day_is_found_from_the_index(connect, store):
    for name in ("quotes_twse", "quotes_tpex"):
        store(name, body("1151229", "1"))
    # 12/28 早於開始存檔；1/1 沒開市；12/31 還沒過完
    store("index_twse", index("1151228", "1151229", "1151230", "1151231"))
    store("quotes_tpex", body("1151230", "2"))
    assert missing(connect, date(2026, 12, 31)) == [(date(2026, 12, 30), "quotes_twse")]
    assert missing(connect, date(2027, 1, 2)) == [
        (date(2026, 12, 30), "quotes_twse"), (date(2026, 12, 31), "quotes_twse"), (date(2026, 12, 31), "quotes_tpex")]


def test_missed_day_in_an_earlier_month_is_still_found(connect, store):
    """指數每月重新開始，只看最新一份會漏掉月底。"""
    for name in ("quotes_twse", "quotes_tpex"):
        store(name, body("1151229", "1"))
    store("index_tpex", index("1151229", "1151230"))
    store("index_tpex", index("1160104"), datetime(2027, 1, 4, 12, tzinfo=timezone.utc))
    for name in ("quotes_twse", "quotes_tpex"):
        store(name, body("1160104", "3"))
    assert missing(connect, date(2027, 1, 5)) == [(date(2026, 12, 30), "quotes_twse"), (date(2026, 12, 30), "quotes_tpex")]


def test_nothing_is_missing_before_the_first_quotes_or_when_complete(connect, store):
    store("index_twse", index("1151229", "1151230"))
    assert missing(connect, date(2027, 1, 5)) == []
    for day in ("1151229", "1151230"):
        for name in ("quotes_twse", "quotes_tpex"):
            store(name, body(day, "1"))
    assert missing(connect, date(2027, 1, 5)) == []


def test_markets_that_start_on_different_days_are_not_a_gap(connect, store):
    """第一次存檔在下午四點：上櫃已經是當天，上市還是前一天。"""
    store("quotes_twse", body("1151230", "1"))
    store("quotes_tpex", body("1151231", "1"))
    store("index_tpex", index("1151229", "1151230", "1151231"))
    assert missing(connect, date(2026, 12, 31)) == []
    assert missing(connect, date(2027, 1, 1)) == [(date(2026, 12, 31), "quotes_twse")]


def test_market_that_never_arrives_is_a_gap(connect, store):
    store("quotes_twse", body("1151230", "1"))
    assert missing(connect, date(2026, 12, 31)) == [(date(2026, 12, 30), "quotes_tpex")]


def test_only_recent_gaps_fail_the_run(connect, store, capsys):
    for name in ("quotes_twse", "quotes_tpex"):
        store(name, body("1151229", "1"))
    store("index_twse", index("1151229", "1151230"))
    assert a.report_missing(connect, date(2026, 12, 31)) is False
    assert "::error::2026-12-30" in capsys.readouterr().out
    assert a.report_missing(connect, date(2027, 1, 7)) is True
    assert "::warning::2026-12-30" in capsys.readouterr().out
