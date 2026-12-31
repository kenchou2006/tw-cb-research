"""逐一執行 migration，確認能指出還缺哪幾個。"""

import os
import sys
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "pipeline"))
import check_schema  # noqa: E402

FILES = sorted((ROOT / "db/migrations").glob("*.sql"))


def test_every_migration_has_a_marker():
    assert list(check_schema.MARKERS) == [path.name for path in FILES]


@pytest.fixture
def conn():
    url = os.environ["TEST_DATABASE_URL"]
    assert psycopg.conninfo.conninfo_to_dict(url).get("host") in ("localhost", "127.0.0.1"), "只能用本機的 PostgreSQL"
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute("drop database if exists check_schema_test")
        admin.execute("create database check_schema_test")
        with psycopg.connect(psycopg.conninfo.make_conninfo(url, dbname="check_schema_test"), autocommit=True) as conn:
            yield conn
        admin.execute("drop database check_schema_test")


def test_missing_migrations_are_named_even_for_a_limited_account(conn):
    for done, path in enumerate(FILES, start=1):
        conn.execute(path.read_text(encoding="utf-8"))
        assert check_schema.missing(conn) == [later.name for later in FILES[done:]]
    # 正式環境用整理資料的帳號執行
    conn.execute("set role open_data_loader")
    assert check_schema.missing(conn) == []
