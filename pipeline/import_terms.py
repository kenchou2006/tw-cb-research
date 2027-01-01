"""匯入人工查證的契約條款與轉換價調整紀錄。

用法：
  python pipeline/import_terms.py 條款.csv 轉換價.csv --check                 只檢查，不連資料庫
  DATABASE_URL=... python pipeline/import_terms.py 條款.csv 轉換價.csv       檢查後寫入

條款.csv（每檔債券一列；日期用 2027-01-31 的格式）：
  bond_code                  債券代號，必須已在資料庫裡
  maturity_redemption_price  到期贖回價，每 100 元面額
  call_start, call_end, call_trigger_ratio, call_trigger_days, call_price
                             股價達門檻的贖回條款，例如 1.3 與 30；確定沒有這項條款時五欄都留空
  conversion_known_through   轉換價紀錄已核對到哪一天
  source_url, checked_by     查證的文件網址與查證人

轉換價.csv（每次生效一列，含發行時的轉換價）：
  bond_code, effective_date, price, announced_date, reason, source_url
  reason 是 issue（發行）、dividend（除權息）、capital_change（減資或增資）、reset（向下重設）、other

任何一列有問題就全部不寫入。
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

SOURCE = "manual_terms"
CALL_COLUMNS = ("call_start", "call_end", "call_trigger_ratio", "call_trigger_days", "call_price")
TERM_COLUMNS = ("bond_code", "maturity_redemption_price", *CALL_COLUMNS, "conversion_known_through", "source_url", "checked_by")
PRICE_COLUMNS = ("bond_code", "effective_date", "price", "announced_date", "reason", "source_url")
REASONS = ("issue", "dividend", "capital_change", "reset", "other")


@dataclass(frozen=True)
class Call:
    start: date
    end: date
    trigger_ratio: Decimal
    trigger_days: int
    price: Decimal


@dataclass(frozen=True)
class Terms:
    bond_code: str
    maturity_redemption_price: Decimal
    call: Call | None
    known_through: date


@dataclass(frozen=True)
class ConversionPrice:
    bond_code: str
    effective_date: date
    price: Decimal
    announced_date: date | None
    reason: str


def as_date(text):
    return date.fromisoformat(text)


def between(low, high):
    def parse(text):
        value = Decimal(text)
        if not low <= value <= high:
            raise ValueError(f"{text} 不在 {low} 到 {high} 之間，請確認單位")
        return value

    return parse


def field(row, name, parse, *, optional=False):
    text = row[name].strip()
    if not text:
        if optional:
            return None
        raise ValueError(f"缺少 {name}")
    try:
        return parse(text)
    except InvalidOperation:
        raise ValueError(f"{name} 不是數字：{text!r}") from None
    except ValueError as error:
        raise ValueError(f"{name}：{error}") from None


def parse_terms(row) -> Terms:
    filled = [name for name in CALL_COLUMNS if row[name].strip()]
    if filled and len(filled) < len(CALL_COLUMNS):
        raise ValueError("贖回條款要五欄都填，或確定沒有時都留空")
    call = None
    if filled:
        call = Call(
            field(row, "call_start", as_date),
            field(row, "call_end", as_date),
            field(row, "call_trigger_ratio", between(1, 3)),
            field(row, "call_trigger_days", int),
            field(row, "call_price", between(90, 130)),
        )
        if call.end < call.start or not 1 <= call.trigger_days <= 60:
            raise ValueError("贖回期間顛倒，或連續天數不合理")
    field(row, "source_url", str), field(row, "checked_by", str)
    return Terms(
        field(row, "bond_code", str),
        field(row, "maturity_redemption_price", between(90, 200)),
        call,
        field(row, "conversion_known_through", as_date),
    )


def parse_price(row) -> ConversionPrice:
    reason = field(row, "reason", str)
    if reason not in REASONS:
        raise ValueError(f"reason 要是 {'、'.join(REASONS)} 其中之一")
    field(row, "source_url", str)
    price = ConversionPrice(
        field(row, "bond_code", str),
        field(row, "effective_date", as_date),
        field(row, "price", between(Decimal("0.01"), 100_000)),
        field(row, "announced_date", as_date, optional=True),
        reason,
    )
    if price.announced_date and price.announced_date > price.effective_date:
        raise ValueError("公告日晚於生效日")
    return price


def read(path, columns, parse, problems):
    items = []
    with open(path, encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        missing = [name for name in columns if name not in (reader.fieldnames or [])]
        if missing:
            problems.append(f"{path} 缺少欄位：{'、'.join(missing)}")
            return items
        for number, row in enumerate(reader, start=2):
            try:
                if None in row or None in row.values():
                    raise ValueError("欄位數和標題列不同")
                items.append(parse(row))
            except ValueError as error:
                problems.append(f"{path} 第 {number} 列：{error}")
    return items


def cross_check(terms, prices):
    """兩份檔案互相核對，回傳問題清單。"""
    problems = []
    by_bond = defaultdict(list)
    for price in prices:
        by_bond[price.bond_code].append(price)
    codes = [item.bond_code for item in terms]
    problems += [f"{code} 在條款裡重複出現" for code in sorted({code for code in codes if codes.count(code) > 1})]
    problems += [f"{code} 有轉換價但沒有條款" for code in sorted(by_bond.keys() - set(codes))]
    for item in terms:
        rows = sorted(by_bond[item.bond_code], key=lambda p: p.effective_date)
        if not rows or rows[0].reason != "issue":
            problems.append(f"{item.bond_code} 的第一筆轉換價必須是發行時的（issue）")
            continue
        if any(row.reason == "issue" for row in rows[1:]):
            problems.append(f"{item.bond_code} 有兩筆發行時的轉換價")
        if len({row.effective_date for row in rows}) < len(rows):
            problems.append(f"{item.bond_code} 同一天有兩筆轉換價")
        if rows[-1].effective_date > item.known_through:
            problems.append(f"{item.bond_code} 的轉換價晚於核對日 {item.known_through}")
        for before, after in zip(rows, rows[1:], strict=False):
            if not Decimal("0.5") <= after.price / before.price <= 2:
                problems.append(f"{item.bond_code} {after.effective_date} 的轉換價變動超過一倍，請再確認")
            elif after.reason == "reset" and after.price >= before.price:
                problems.append(f"{item.bond_code} {after.effective_date} 是向下重設，轉換價卻沒有降低")
    return problems


def check_against_database(conn, terms, prices):
    """和開放資料的發行資料核對。"""
    bonds = {
        row[0]: row[1:]
        for row in conn.execute(
            """select b.bond_code, b.issue_date, b.maturity_date, c.price from core.bond b
               left join core.conversion_price c on c.bond_code = b.bond_code and c.effective_date = b.issue_date
                 and c.source_id <> %s""",
            (SOURCE,),
        )
    }
    problems = []
    for item in terms:
        if item.bond_code not in bonds:
            problems.append(f"{item.bond_code} 不在資料庫裡")
            continue
        issued, maturity, price = bonds[item.bond_code]
        first = min((p for p in prices if p.bond_code == item.bond_code), key=lambda p: p.effective_date)
        if first.effective_date != issued:
            problems.append(f"{item.bond_code} 發行日應是 {issued}，檔案寫 {first.effective_date}")
        if price is not None and price != first.price:
            problems.append(f"{item.bond_code} 發行時轉換價應是 {price.normalize():f}，檔案寫 {first.price}")
        if item.call and not issued <= item.call.start <= item.call.end <= maturity:
            problems.append(f"{item.bond_code} 的贖回期間不在 {issued} 到 {maturity} 之間")
    return problems


def save(conn, terms, prices):
    conn.execute(
        """insert into core.data_source values (%s, '人工查證的發行條款', '公開資訊觀測站', 'https://mops.twse.com.tw',
             '公開資訊，逐檔人工查閱', '發行辦法與公告，由研究者逐檔查證', false) on conflict do nothing""",
        (SOURCE,),
    )
    codes = [item.bond_code for item in terms]
    conn.execute("delete from core.call_term where bond_code = any(%s)", (codes,))
    # 發行時的轉換價保留開放資料那一筆
    conn.execute("delete from core.conversion_price where bond_code = any(%s) and source_id = %s", (codes, SOURCE))
    with conn.cursor() as cursor:
        cursor.executemany(
            """update core.bond set maturity_redemption_price = %s, call_terms_known = true,
                 conversion_price_known_through = %s where bond_code = %s""",
            [(t.maturity_redemption_price, t.known_through, t.bond_code) for t in terms],
        )
        cursor.executemany(
            """insert into core.call_term (bond_code, start_date, end_date, kind, trigger_ratio, trigger_days, redemption_price, source_id)
               values (%s, %s, %s, 'price_trigger', %s, %s, %s, %s)""",
            [(t.bond_code, t.call.start, t.call.end, t.call.trigger_ratio, t.call.trigger_days, t.call.price, SOURCE)
             for t in terms if t.call],
        )  # fmt: skip
        cursor.executemany(
            """insert into core.conversion_price (bond_code, effective_date, price, announced_date, reason, source_id)
               values (%s, %s, %s, %s, %s, %s) on conflict (bond_code, effective_date) do nothing""",
            [(p.bond_code, p.effective_date, p.price, p.announced_date, p.reason, SOURCE) for p in prices],
        )


def main():
    parser = argparse.ArgumentParser(description="匯入人工查證的契約條款與轉換價")
    parser.add_argument("terms")
    parser.add_argument("prices")
    parser.add_argument("--check", action="store_true", help="只檢查檔案，不連資料庫")
    options = parser.parse_args()
    problems = []
    terms = read(options.terms, TERM_COLUMNS, parse_terms, problems)
    prices = read(options.prices, PRICE_COLUMNS, parse_price, problems)
    problems += cross_check(terms, prices) if not problems else []
    if problems:
        sys.exit("\n".join([*problems, "沒有寫入任何資料"]))
    if options.check:
        print(f"檔案沒有問題：{len(terms)} 檔債券，{len(prices)} 筆轉換價")
        return
    if not os.environ.get("DATABASE_URL"):
        sys.exit("請設定 DATABASE_URL；只檢查檔案請加 --check")
    import psycopg  # 只檢查檔案時不需要安裝

    try:
        with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=30) as conn:
            problems = check_against_database(conn, terms, prices)
            if problems:
                sys.exit("\n".join([*problems, "沒有寫入任何資料"]))
            save(conn, terms, prices)
    except psycopg.Error as error:
        sys.exit(f"資料庫錯誤 {type(error).__name__}，沒有寫入任何資料")
    print(f"已匯入 {len(terms)} 檔債券，{len(prices)} 筆轉換價")


if __name__ == "__main__":
    main()
