"""確認資料庫已執行存放庫裡的每個 migration；有缺少時列出檔名並以失敗結束。

用法：DATABASE_URL=... python pipeline/check_schema.py

只讀系統目錄，任何帳號都能執行。新增 migration 時，要在 MARKERS 加上一個只有它會建立的欄位。
"""

from __future__ import annotations

import os
import sys

import psycopg

# 每個檔案都在一個交易裡，所以有這個欄位就代表整份都執行過
MARKERS = {
    "0001_init.sql": ("core", "bond", "bond_code"),
    "0002_open_data_archive.sql": ("archive", "open_data_snapshot", "body"),
    "0003_open_data_in_core.sql": ("core", "bond", "conversion_price_known_through"),
    "0004_valuation_inputs.sql": ("core", "credit_spread", "spread"),
    "0005_investor_checks.sql": ("core", "bond_event", "redemption_price"),
    "0006_valuation_sources.sql": ("core", "stock_ex_date", "ex_date"),
    "0007_study_results.sql": ("core", "regression_estimate", "coefficient"),
    "0008_bond_quote_details.sql": ("core", "bond_daily_price", "average_price"),
}


def missing(conn) -> list[str]:
    found = conn.execute(
        """select n.nspname, c.relname, a.attname from pg_attribute a
           join pg_class c on c.oid = a.attrelid join pg_namespace n on n.oid = c.relnamespace
           where n.nspname in ('core', 'archive') and a.attnum > 0 and not a.attisdropped"""
    ).fetchall()
    columns = {tuple(row) for row in found}
    return [name for name, marker in MARKERS.items() if marker not in columns]


def main():
    if not os.environ.get("DATABASE_URL"):
        sys.exit("請設定 DATABASE_URL")
    try:
        with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=30) as conn:
            names = missing(conn)
    except psycopg.Error as error:
        sys.exit(f"資料庫錯誤 {type(error).__name__}")
    if names:
        print(f"::error::資料庫還沒執行這些 migration：{'、'.join(names)}。請依編號順序執行 db/migrations/ 裡的檔案", flush=True)
        sys.exit(1)
    print(f"資料庫結構完整，{len(MARKERS)} 個 migration 都執行過", flush=True)


if __name__ == "__main__":
    main()
