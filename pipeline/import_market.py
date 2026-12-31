"""匯入取得授權的可轉債每日行情，或人工設定的信用利差。

用法：
  python pipeline/import_market.py quotes 行情.csv --check                          只檢查，不連資料庫
  DATABASE_URL=... python pipeline/import_market.py quotes 行情.csv --license "授權單位、範圍與期限"
  DATABASE_URL=... python pipeline/import_market.py spreads 利差.csv

行情.csv（每檔每個交易日一列，沒有成交的日子也要有；日期用 2027-01-31 的格式，價格是每 100 元面額）：
  bond_code, trade_date, volume              債券代號、交易日、成交張數（沒有成交填 0）
  open, high, low, close, average_price      沒有成交時留空，不要填參考價
  reference_price, trade_count, amount       參考價、成交筆數、成交金額（元）；沒有就留空

利差.csv（每次改變一列）：
  bond_code, effective_date                  債券代號、從哪一天起可以得知
  spread                                     信用利差，小數（0.02 是 2 個百分點）
  spread_set                                 base（主要結果）、low 或 high
  method                                     怎麼決定的，例如「TCRI 5 級，同級 3 年期公司債減公債」

任何一列有問題就全部不寫入。同一檔同一天重新匯入時，以新的檔案為準。
行情來源預設不公開；網站不會顯示原始行情，也不會顯示由它算出的偏誤。
"""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from datetime import date
from decimal import Decimal

from import_terms import as_date, between, field, read

QUOTES, SPREADS = "licensed_bond_quotes", "manual_spreads"
PRICES = ("open", "high", "low", "close", "average_price")
QUOTE_COLUMNS = ("bond_code", "trade_date", *PRICES, "reference_price", "volume", "trade_count", "amount")
SPREAD_COLUMNS = ("bond_code", "effective_date", "spread", "spread_set", "method")


def whole(text):
    value = Decimal(text.replace(",", ""))
    if value < 0 or value != value.to_integral_value():
        raise ValueError(f"{text} 要是 0 以上的整數")
    return int(value)


def parse_quote(row) -> dict:
    price = between(Decimal("1"), Decimal("2000"))
    quote = {
        "bond_code": field(row, "bond_code", str),
        "trade_date": field(row, "trade_date", as_date),
        "volume": field(row, "volume", whole),
        "trade_count": field(row, "trade_count", whole, optional=True),
        "amount": field(row, "amount", whole, optional=True),
    } | {name: field(row, name, price, optional=True) for name in (*PRICES, "reference_price")}
    if quote["trade_date"].weekday() > 5:
        raise ValueError("交易日是星期日")
    if quote["volume"] == 0:
        filled = [name for name in PRICES if quote[name] is not None]
        if filled:
            raise ValueError(f"沒有成交，卻有 {'、'.join(filled)}；參考價請填在 reference_price")
        return quote
    if quote["close"] is None:
        raise ValueError("有成交卻沒有收盤價")
    low, high = quote["low"], quote["high"]
    if low is not None and high is not None:
        for name in ("open", "close", "average_price"):
            # 均價四捨五入後可能略超出範圍
            if quote[name] is not None and not low - Decimal("0.01") <= quote[name] <= high + Decimal("0.01"):
                raise ValueError(f"{name} 不在最高與最低價之間")
    if quote["amount"] and quote["average_price"]:
        # 每張面額 10 萬元。單位填錯（例如仟元）時會差很多
        expected = quote["volume"] * quote["average_price"] * 1000
        if not Decimal("0.9") <= quote["amount"] / expected <= Decimal("1.1"):
            raise ValueError("成交金額和張數乘以均價差超過一成，請確認單位是元與張")
    return quote


def parse_spread(row) -> dict:
    name = field(row, "spread_set", str)
    if name not in ("base", "low", "high"):
        raise ValueError("spread_set 要是 base、low 或 high")
    return {
        "bond_code": field(row, "bond_code", str),
        "effective_date": field(row, "effective_date", as_date),
        # 超過 20 個百分點多半是把 2% 寫成 2
        "spread": field(row, "spread", between(0, Decimal("0.2"))),
        "spread_set": name,
        "method": field(row, "method", str),
    }


def repeated(items, keys) -> list[str]:
    counts = Counter(tuple(item[key] for key in keys) for item in items)
    return [f"{'、'.join(map(str, key))} 重複出現" for key, count in counts.items() if count > 1]


def ordered_spreads(items) -> list[str]:
    """同一檔同一天，低的一組不能高於基準，高的一組不能低於基準。"""
    found = {}
    for item in items:
        found.setdefault((item["bond_code"], item["effective_date"]), {})[item["spread_set"]] = item["spread"]
    return [
        f"{code} {day} 的三組利差順序不對"
        for (code, day), sets in found.items()
        if (values := [sets[name] for name in ("low", "base", "high") if name in sets]) != sorted(values)
    ]


def against_database(conn, items, day: str) -> list[str]:
    """債券要已經在資料庫裡，日期要在流通期間內。"""
    bonds = {row[0]: row[1:] for row in conn.execute("select bond_code, issue_date, maturity_date from core.bond")}
    problems = [f"{code} 不在資料庫裡" for code in sorted({item["bond_code"] for item in items} - set(bonds))]
    outside = Counter()
    for item in items:
        issued, maturity = bonds.get(item["bond_code"], (date.min, date.max))
        outside[item["bond_code"]] += day == "trade_date" and not issued <= item[day] <= maturity
    return problems + [f"{code} 有 {count} 天不在發行日到到期日之間" for code, count in sorted(outside.items()) if count]


def save_quotes(conn, items, license_text: str) -> None:
    conn.execute(
        """insert into core.data_source (source_id, name, publisher, license, attribution, public_display)
           values (%s, '可轉債每日行情', '證券櫃檯買賣中心', %s, '授權使用，原始行情不公開', false)
           on conflict (source_id) do update set license = excluded.license""",
        (QUOTES, license_text),
    )
    names = list(QUOTE_COLUMNS)
    with conn.cursor() as cursor:
        cursor.executemany(
            f"""insert into core.bond_daily_price ({', '.join(names)}, source_id)
                values ({', '.join(f'%({name})s' for name in names)}, '{QUOTES}')
                on conflict (bond_code, trade_date) do update set
                  {', '.join(f'{name} = excluded.{name}' for name in names[2:])}, source_id = excluded.source_id""",
            items,
        )


def save_spreads(conn, items) -> None:
    conn.execute(
        """insert into core.data_source (source_id, name, publisher, license, attribution, public_display)
           values (%s, '信用利差設定', '研究者', '研究者自行設定', '依研究計畫的分級原則設定', false) on conflict do nothing""",
        (SPREADS,),
    )
    with conn.cursor() as cursor:
        cursor.executemany(
            """insert into core.credit_spread (bond_code, effective_date, spread, spread_set, method, source_id)
               values (%(bond_code)s, %(effective_date)s, %(spread)s, %(spread_set)s, %(method)s, 'manual_spreads')
               on conflict (bond_code, spread_set, effective_date) do update set spread = excluded.spread, method = excluded.method""",
            items,
        )


def main():
    parser = argparse.ArgumentParser(description="匯入可轉債行情或信用利差")
    parser.add_argument("kind", choices=("quotes", "spreads"))
    parser.add_argument("file")
    parser.add_argument("--license", help="行情的授權單位、範圍與期限，會記在資料來源")
    parser.add_argument("--check", action="store_true", help="只檢查檔案，不連資料庫")
    options = parser.parse_args()
    quotes, problems = options.kind == "quotes", []
    if quotes:
        items = read(options.file, QUOTE_COLUMNS, parse_quote, problems)
        problems += repeated(items, ("bond_code", "trade_date"))
    else:
        items = read(options.file, SPREAD_COLUMNS, parse_spread, problems)
        problems += repeated(items, ("bond_code", "effective_date", "spread_set")) + ordered_spreads(items)
    if not items and not problems:
        problems.append("檔案沒有任何資料")
    if problems:
        shown = [*problems[:50], *([f"另有 {len(problems) - 50} 個問題"] if len(problems) > 50 else [])]
        sys.exit("\n".join([*shown, "沒有寫入任何資料"]))
    if options.check:
        print(f"檔案沒有問題：{len(items)} 列，{len({item['bond_code'] for item in items})} 檔債券")
        return
    if quotes and not options.license:
        sys.exit("請用 --license 寫明行情的授權單位、範圍與期限")
    if not os.environ.get("DATABASE_URL"):
        sys.exit("請設定 DATABASE_URL；只檢查檔案請加 --check")
    import psycopg  # 只檢查檔案時不需要安裝

    try:
        with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=30) as conn:
            problems = against_database(conn, items, "trade_date" if quotes else "effective_date")
            if problems:
                sys.exit("\n".join([*problems, "沒有寫入任何資料"]))
            if quotes:
                save_quotes(conn, items, options.license)
            else:
                save_spreads(conn, items)
    except psycopg.Error as error:
        sys.exit(f"資料庫錯誤 {type(error).__name__}，沒有寫入任何資料")
    print(f"已匯入 {len(items)} 列")


if __name__ == "__main__":
    main()
