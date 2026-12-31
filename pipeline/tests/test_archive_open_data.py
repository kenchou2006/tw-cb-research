import csv
import gzip
import http.client
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import archive_open_data as a  # noqa: E402

NOW = datetime(2026, 12, 31, 0, 17, tzinfo=timezone.utc)
QUOTES = a.Dataset("quotes", "行情", 1, "https://example.test/q", daily=True, min_rows=1)
REPORT = a.Dataset("report", "財報", 2, "https://example.test/r")


def body(day, *values, key="Date"):
    return json.dumps([{key: day, "公司代號": str(i), "值": v} for i, v in enumerate(values)],
                      ensure_ascii=False).encode()


def manifest(root):
    with open(root / "manifest.csv", encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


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


def test_saves_original_bytes_and_records_them(tmp_path):
    raw = body("1151230", "9.88")
    assert a.save(QUOTES, raw, tmp_path, NOW) == "saved"
    [row] = manifest(tmp_path)
    assert row["path"] == "quotes/2026/2026-12-30.json.gz"
    assert gzip.decompress((tmp_path / row["path"]).read_bytes()) == raw
    assert (row["data_date"], row["rows"], row["fetched_at"]) == ("2026-12-30", "1", "2026-12-31T00:17:00Z")


def test_same_trading_day_is_not_saved_twice(tmp_path):
    a.save(QUOTES, body("1151230", "1", "2"), tmp_path, NOW)
    reordered = json.dumps(json.loads(body("1151230", "1", "2"))[::-1]).encode()
    assert a.save(QUOTES, reordered, tmp_path, NOW) == "unchanged"
    assert len(manifest(tmp_path)) == 1


def test_corrected_trading_day_keeps_both_versions(tmp_path):
    a.save(QUOTES, body("1151230", "1"), tmp_path, NOW)
    assert a.save(QUOTES, body("1151230", "2"), tmp_path, NOW) == "saved"
    assert [r["path"] for r in manifest(tmp_path)] == [
        "quotes/2026/2026-12-30.json.gz", "quotes/2026/2026-12-30_r2.json.gz"]


def test_new_trading_day_is_saved_even_when_values_match(tmp_path):
    a.save(QUOTES, body("1151229", "1"), tmp_path, NOW)
    assert a.save(QUOTES, body("1151230", "1"), tmp_path, NOW) == "saved"


def test_previous_trading_day_served_again_is_not_a_correction(tmp_path):
    a.save(QUOTES, body("1151229", "1"), tmp_path, NOW)
    a.save(QUOTES, body("1151230", "2"), tmp_path, NOW)
    assert a.save(QUOTES, body("1151229", "1"), tmp_path, NOW) == "unchanged"


def test_report_with_only_a_new_print_date_is_not_saved(tmp_path):
    a.save(REPORT, body("1151230", "1", key="出表日期"), tmp_path, NOW)
    assert a.save(REPORT, body("1151231", "1", key="出表日期"), tmp_path, NOW) == "unchanged"
    assert a.save(REPORT, body("1160101", "9", key="出表日期"), tmp_path, NOW) == "saved"


def test_blank_placeholder_row_counts_as_empty(tmp_path):
    raw = json.dumps([{"Date": "1100616", "公司代號": ""}]).encode()
    assert a.save(REPORT, raw, tmp_path, NOW) == "empty"
    assert not (tmp_path / "manifest.csv").exists()


@pytest.mark.parametrize("raw", [
    b"<html>blocked</html>",
    b'{"error": 1}',
    b"[1]",
    b"[]",
    b'[{"Date": "1151230", "x": ""}]',
    b'[{"x": "1"}]',
])
def test_unusable_quotes_are_rejected(tmp_path, raw):
    with pytest.raises(a.BadData):
        a.save(QUOTES, raw, tmp_path, NOW)
    assert list(tmp_path.iterdir()) == []


def test_quotes_that_stopped_updating_are_reported(tmp_path):
    with pytest.raises(a.BadData, match="2026-12-01"):
        a.save(QUOTES, body("1151201", "1"), tmp_path, NOW)


def test_one_failed_source_does_not_stop_the_others(tmp_path):
    def fetch(url):
        if url == QUOTES.url:
            raise OSError("連線中斷")
        return body("1151230", "1")
    results = a.run([QUOTES, REPORT], tmp_path, fetch, NOW)
    assert results["quotes"].startswith("failed") and "連線中斷" in results["quotes"]
    assert results["report"] == "saved"


def test_archive_readme_attributes_every_source(tmp_path):
    a.run([QUOTES, REPORT], tmp_path, lambda url: body("1151230", "1"), NOW)
    text = (tmp_path / "README.md").read_text(encoding="utf-8")
    for d in (QUOTES, REPORT):
        assert d.title in text and f"https://data.gov.tw/dataset/{d.gov_id}" in text
    assert "https://data.gov.tw/license" in text


def test_fetch_retries_then_succeeds():
    answers = [OSError("525"), b"ok"]
    waits = []

    def open_url(url):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    assert a.fetch("u", open_url, waits.append) == b"ok"
    assert len(waits) == 1


def test_fetch_retries_when_the_response_is_cut_off():
    answers = [http.client.IncompleteRead(b"par"), b"ok"]

    def open_url(url):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer
    assert a.fetch("u", open_url, lambda s: None) == b"ok"


def test_fetch_gives_up_after_three_attempts():
    calls = []

    def open_url(url):
        calls.append(url)
        raise OSError("down")
    with pytest.raises(OSError):
        a.fetch("u", open_url, lambda s: None)
    assert len(calls) == 3


def test_dataset_names_and_urls_are_unique():
    assert len({d.name for d in a.DATASETS}) == len({d.url for d in a.DATASETS}) == len(a.DATASETS)
