"""把存檔的開放資料整理進網站用的資料表（core）。

用法：
  DATABASE_URL=... python pipeline/load_open_data.py         只處理還沒匯入的存檔
  DATABASE_URL=... python pipeline/load_open_data.py --all   全部重新處理（改過轉換規則後使用）

讀 archive.open_data_snapshot（由 archive_open_data.py 寫入），不直接連來源。
只收公開發行的可轉債，以及它們的發行公司。來源沒有的欄位留空，不用預設值代替。
每份存檔各用一個交易。內容不能用的存檔會記為失敗並跳過，之後的日期照常匯入，最後以結束代碼 1 回報。
失敗的存檔不會再試；改好轉換規則後用 --all 重新處理。
"""

import os
import re
import sys
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from archive_open_data import BadData, parse_date

LICENSE = "政府資料開放授權條款－第1版"
# source_id: (名稱, 產製機關, 主要資料集編號, 出處說明)
SOURCES = {
    "tpex_cb_issuance": ("轉（交）換債發行資料", "證券櫃檯買賣中心", 11406, "資料集 11406"),
    "twse_quotes": ("上市個股日成交資訊", "臺灣證券交易所", 11549, "資料集 11549"),
    "tpex_quotes": ("上櫃股票收盤行情", "證券櫃檯買賣中心", 11371, "資料集 11371"),
    "twse_financials": ("上市公司資產負債表與綜合損益表", "臺灣證券交易所", 94831,
                        "資料集 94829 至 94834、91995、91996、91998 至 92001"),
    "tpex_financials": ("上櫃公司資產負債表與綜合損益表", "證券櫃檯買賣中心", 91967,
                        "資料集 91965 至 91970、94850、94852 至 94856"),
    # 以下由 load_events.py 使用
    "twse_exright": ("上市股票除權除息預告表", "臺灣證券交易所", 89748, "資料集 89748"),
    "tpex_exright": ("上櫃股票除權除息預告表與計算結果表", "證券櫃檯買賣中心", 11633, "資料集 11633、11634"),
    "twse_alerts": ("集中市場處置有價證券", "臺灣證券交易所", 29082, "資料集 29082"),
    "tpex_alerts": ("上櫃處置有價證券資訊", "證券櫃檯買賣中心", 11396, "資料集 11396"),
    "twse_news": ("上市公司每日重大訊息", "臺灣證券交易所", 18415, "資料集 18415"),
    "tpex_news": ("上櫃公司每日重大訊息", "證券櫃檯買賣中心", 18418, "資料集 18418"),
    "cbc_rates": ("資本市場利率", "中央銀行", 10840, "資料集 10840"),
}

# 壞列超過這個比例時視為來源格式改變，整類不匯入
MAX_REJECTED = 0.05
# 一次消失的債券超過這個比例時，視為來源不完整，不當成下櫃
MAX_DELISTED = 0.2


# 交換公司債：換到的是別家公司的股票，不在研究範圍，來源也沒有標的欄位。
# 140201 換亞泥、140202 換遠百：https://www.ctee.com.tw/news/20240808701355-430201
EXCHANGEABLE = {"140201", "140202"}

# 表示存檔內容本身有問題，重試也不會成功。連線中斷等其他資料庫錯誤不算，下次會再試
BAD_CONTENT = (BadData, KeyError, AttributeError, TypeError, psycopg.DataError, psycopg.IntegrityError)


class BadRow(Exception):
    """單一列不能用；其他列照常匯入。"""


def number(row, *keys, optional=False):
    """第一個存在的欄位；空白、「----」與「尚未公告」回傳 None。欄位都不存在表示來源格式改變，會讓整類匯入失敗。"""
    for key in keys:
        if key in row:
            text = (row[key] or "").replace(",", "").strip()
            if not text.strip("-") or text == "尚未公告":
                return None
            try:
                return Decimal(text)
            except InvalidOperation:
                raise BadRow(f"{key} 不是數字：{text!r}") from None
    if optional:
        return None
    raise KeyError("／".join(keys))


def positive(row, *keys):
    """來源用 0 表示沒有值的欄位。"""
    value = number(row, *keys)
    return value if value else None


def day(row, key):
    text = row[key].strip()
    if not text:
        return None
    try:
        return parse_date(text)
    except BadData as error:
        raise BadRow(f"{key} {error}") from None


def required(value, label):
    if value is None:
        raise BadRow(f"缺少{label}")
    return value


# ---------------------------------------------------------------- 逐列轉換


@dataclass(frozen=True)
class BondRow:
    code: str
    name: str
    stock_id: str
    stock_name: str
    issue_date: date
    maturity_date: date
    conversion_start: date | None
    conversion_end: date | None
    issue_amount: Decimal
    outstanding: Decimal
    coupon_rate: Decimal
    is_secured: bool
    guarantor: str | None
    conversion_price: Decimal | None
    put_date: date | None
    put_price: Decimal | None


def is_public_bond(row):
    """上櫃交易的公開發行可轉債。私募債（OfferingMethod 8）不在櫃買中心交易，代號也不固定。"""
    return row["OfferingMethod"] == "7" and row["ListingStatus"] == "2"


def is_exchangeable(row):
    """來源沒有欄位可以區分，只有簡稱帶「E1」這類編號。寧可漏收，也不要配錯標的股票。"""
    return row["BondCode"].strip() in EXCHANGEABLE or re.search(r"E\d", row["ShortName"]) is not None


def parse_bond(row):
    prefix = "Conversion/Exchange"
    guaranteed = {"1": True, "2": False}.get(row["Guaranteed"])
    if row["Currency"] != "1":
        raise BadRow(f"幣別不是新臺幣：{row['Currency']!r}")
    bond = BondRow(
        code=row["BondCode"].strip(),
        name=row["ShortName"].strip(),
        stock_id=row["IssuerCode"].strip(),
        stock_name=row["IssuerName"].strip(),
        issue_date=required(day(row, "IssueDate"), "發行日"),
        maturity_date=required(day(row, "MaturityDate"), "到期日"),
        conversion_start=day(row, prefix + "PeriodStartDate"),
        conversion_end=day(row, prefix + "PeriodEndDate"),
        issue_amount=required(positive(row, "IssueAmount"), "發行總額"),
        outstanding=required(number(row, "OutstandingAmount"), "餘額"),
        coupon_rate=required(number(row, "CouponRate"), "票面利率") / 100,
        is_secured=required(guaranteed, "擔保情形"),
        guarantor=row["GuaranteeDescription"].strip() or None,
        conversion_price=positive(row, prefix + "PriceAtIssuance"),
        put_date=day(row, "PutOptionDate"),
        put_price=positive(row, "PutOptionPrice"),
    )
    if not bond.code or not bond.name or not bond.stock_id:
        raise BadRow("缺少代號或名稱")
    if bond.maturity_date <= bond.issue_date:
        raise BadRow("到期日不晚於發行日")
    if bond.conversion_start and bond.conversion_end and bond.conversion_end < bond.conversion_start:
        raise BadRow("可轉換期間顛倒")
    if not 0 <= bond.outstanding <= bond.issue_amount:
        raise BadRow("餘額超出發行總額")
    return bond


@dataclass(frozen=True)
class QuoteRow:
    stock_id: str
    trade_date: date
    open: Decimal | None
    high: Decimal | None
    low: Decimal | None
    close: Decimal | None
    volume: Decimal


def parse_quote(row):
    quote = QuoteRow(
        stock_id=(row.get("Code") or row["SecuritiesCompanyCode"]).strip(),
        trade_date=required(day(row, "Date"), "日期"),
        open=positive(row, "OpeningPrice", "Open"),
        high=positive(row, "HighestPrice", "High"),
        low=positive(row, "LowestPrice", "Low"),
        close=positive(row, "ClosingPrice", "Close"),
        volume=number(row, "TradeVolume", "TradingShares") or Decimal(0),
    )
    if quote.close and quote.high and quote.low and not quote.low <= quote.close <= quote.high:
        raise BadRow("收盤價不在最高與最低價之間")
    return quote


REPORT_KEYS = [
    "公司代號", "SecuritiesCompanyCode", "年度", "Year", "季別", "Season",
    "資產總計", "資產總額", "負債總計", "負債總額", "權益總計", "權益總額", "流動資產", "流動負債",
    "營業收入", "收益", "收入", "營業利益（損失）", "營業利益", "本期淨利（淨損）", "本期稅後淨利（淨損）",
]  # fmt: skip


def report_key(row):
    year = required(number(row, "年度", "Year"), "年度")
    quarter = required(number(row, "季別", "Season"), "季別")
    if quarter not in (1, 2, 3, 4):
        raise BadRow(f"季別 {quarter}")
    return (row.get("公司代號") or row["SecuritiesCompanyCode"]).strip(), int(year) + 1911, int(quarter)


def thousands(value):
    """財報以仟元為單位。"""
    return None if value is None else value * 1000


def parse_balance(row):
    assets = required(positive(row, "資產總計", "資產總額"), "資產總額")
    liabilities = required(number(row, "負債總計", "負債總額"), "負債總額")
    equity = required(number(row, "權益總計", "權益總額"), "權益總額")
    if abs(assets - liabilities - equity) > 2:
        raise BadRow("資產不等於負債加權益")
    if liabilities < 0 or any((number(row, key, optional=True) or 0) < 0 for key in ("流動資產", "流動負債")):
        raise BadRow("資產或負債是負數")
    return {  # 金融業沒有流動資產與流動負債
        "total_assets": thousands(assets),
        "total_liabilities": thousands(liabilities),
        "current_assets": thousands(number(row, "流動資產", optional=True)),
        "current_liabilities": thousands(number(row, "流動負債", optional=True)),
    }


def parse_income(row, industry):
    # 保險業與金控業的 API 欄位名稱和內容錯位，銀行業沒有單一的收入欄位，所以收入與營業利益留空
    has_revenue = industry in ("ci", "bd", "mim")
    return {
        "revenue": thousands(number(row, "營業收入", "收益", "收入")) if has_revenue else None,
        "operating_income": thousands(number(row, "營業利益（損失）", "營業利益")) if has_revenue else None,
        "net_income": thousands(number(row, "本期淨利（淨損）", "本期稅後淨利（淨損）")),
    }


# ---------------------------------------------------------------- 匯入


class Report:
    """累計一份存檔的讀取與退回列數。"""

    def __init__(self):
        self.read = 0
        self.rejected = []
        self.notes = []

    def parse(self, function, row, label, *args):
        self.read += 1
        try:
            return function(row, *args)
        except BadRow as error:
            self.reject(label, error)
            return None

    def reject(self, label, reason):
        self.rejected.append(f"{label}：{reason}")

    def message(self):
        shown = self.rejected[:5] + ([f"另有 {len(self.rejected) - 5} 列"] if len(self.rejected) > 5 else [])
        return "；".join([*self.notes, *shown]) or None


def save_sources(conn):
    for source_id, (name, publisher, dataset, detail) in SOURCES.items():
        conn.execute(
            """insert into core.data_source (source_id, name, publisher, url, license, attribution, public_display)
               values (%s, %s, %s, %s, %s, %s, true)
               on conflict (source_id) do update set name = excluded.name, publisher = excluded.publisher,
                 url = excluded.url, license = excluded.license, attribution = excluded.attribution""",
            (source_id, name, publisher, f"https://data.gov.tw/dataset/{dataset}", LICENSE,
             f"{publisher}，政府資料開放平臺{detail}，依{LICENSE}使用"))


def snapshots(conn, prefixes, *, everything):
    """每個資料日期的最新版本，由舊到新。everything 為 False 時略過已處理的（包含失敗的）。"""
    return conn.execute(
        """select * from (
             select distinct on (dataset, data_date) snapshot_id, dataset, data_date,
                    (fetched_at at time zone 'Asia/Taipei')::date as fetched_on
             from archive.open_data_snapshot
             where dataset like any(%s)
             order by dataset, data_date, revision desc
           ) s
           where %s or not exists (select from core.ingest_run r where r.snapshot_id = s.snapshot_id)
           order by data_date, snapshot_id""",
        ([prefix + "%" for prefix in prefixes], everything)).fetchall()


def check(snapshot, report):
    if len(report.rejected) > max(MAX_REJECTED * report.read, 1):
        raise BadData(f"{snapshot['dataset']} {snapshot['data_date']} 退回過多：{report.message()}")


def finish(conn, snapshot, report, source_of):
    check(snapshot, report)
    conn.execute(
        """insert into core.ingest_run
             (source_id, snapshot_id, data_date, finished_at, status, rows_read, rows_rejected, message)
           values (%s, %s, %s, now(), 'succeeded', %s, %s, %s)""",
        (source_of(snapshot), snapshot["snapshot_id"], snapshot["data_date"], report.read, len(report.rejected), report.message()))
    print(f"{snapshot['dataset']} {snapshot['data_date']}：讀取 {report.read} 列，退回 {len(report.rejected)} 列", flush=True)


def fail(conn, snapshot, error, source_of):
    message = str(error) if isinstance(error, BadData) else f"{type(error).__name__} {error}"
    if isinstance(error, psycopg.Error):
        message = f"資料庫錯誤 {type(error).__name__}"
    print(f"::error::{snapshot['dataset']} {snapshot['data_date']} 不能匯入：{message}", flush=True)
    conn.execute(
        """insert into core.ingest_run (source_id, snapshot_id, data_date, finished_at, status, message)
           values (%s, %s, %s, now(), 'failed', %s)""",
        (source_of(snapshot), snapshot["snapshot_id"], snapshot["data_date"], message))


def each_snapshot(conn, pending, load, source_of):
    """逐份處理，各自成為一個交易。回傳是否全部成功。"""
    succeeded = True
    for snapshot in pending:
        report = Report()
        try:
            with conn.transaction():
                load(snapshot, report)
                finish(conn, snapshot, report, source_of)
        except BAD_CONTENT as error:
            fail(conn, snapshot, error, source_of)
            succeeded = False
    return succeeded


def stock_markets(conn):
    """目前在上市或上櫃行情裡的股票代號。"""
    rows = conn.execute(
        """select case s.dataset when 'quotes_twse' then 'TWSE' else 'TPEX' end as market,
                  coalesce(q->>'Code', q->>'SecuritiesCompanyCode') as stock_id
           from (select distinct on (dataset) dataset, body from archive.open_data_snapshot
                 where dataset in ('quotes_twse', 'quotes_tpex')
                 order by dataset, data_date desc, revision desc) s, json_array_elements(s.body) q""")
    return {row["stock_id"].strip(): row["market"] for row in rows if row["stock_id"]}


def load_bonds(conn, everything):
    pending = snapshots(conn, ["cb_issuance"], everything=everything)
    if not pending:
        return True
    markets = {row["stock_id"]: row["market"] for row in conn.execute("select stock_id, market from core.stock")}
    markets |= stock_markets(conn)

    def load(snapshot, report):
        body = conn.execute("select body from archive.open_data_snapshot where snapshot_id = %s",
                            (snapshot["snapshot_id"],)).fetchone()["body"]
        issued = {row["bond_code"]: row["issue_date"] for row in conn.execute("select bond_code, issue_date from core.bond")}
        public = [row for row in body if is_public_bond(row)]
        rows = [row for row in public if not is_exchangeable(row)]
        report.notes.append(f"略過 {len(body) - len(public)} 列私募債、{len(public) - len(rows)} 列交換公司債")
        for row in public:
            if is_exchangeable(row) and row["BondCode"].strip() not in EXCHANGEABLE:
                warning = f"{row['BondCode']} {row['ShortName']} 疑似交換公司債，已略過，請核對後更新 EXCHANGEABLE"
                report.notes.append(warning)
                print(f"::warning::{warning}", flush=True)
        bonds = []
        for row in rows:
            bond = report.parse(parse_bond, row, row["BondCode"])
            if bond is None:
                continue
            if bond.stock_id not in markets:
                report.reject(bond.code, f"發行公司 {bond.stock_id} 不在上市或上櫃行情裡")
            elif issued.setdefault(bond.code, bond.issue_date) != bond.issue_date:
                report.reject(bond.code, "代號與既有的另一檔債券相同，但發行日不同")
            else:
                bonds.append(bond)
        save_bonds(conn, bonds, markets, snapshot["data_date"])
        # 退回的債券仍在來源裡，不能當成下櫃
        mark_delisted(conn, [row["BondCode"].strip() for row in rows], snapshot["data_date"])
        rebuild_events(conn)

    return each_snapshot(conn, pending, load, source_of)


def save_bonds(conn, bonds, markets, data_date):
    # 整批送出；逐列往返 Neon 會很慢
    rows = [vars(bond) | {"market": markets[bond.stock_id], "as_of": data_date, "source": "tpex_cb_issuance",
                          # 只知道發行時的轉換價，之後有沒有調整要靠其他來源
                          "known_through": bond.issue_date if bond.conversion_price else None} for bond in bonds]
    with conn.cursor() as cursor:
        cursor.executemany(
            """insert into core.stock (stock_id, name, market, source_id)
               values (%(stock_id)s, %(stock_name)s, %(market)s, %(source)s)
               on conflict (stock_id) do update set name = excluded.name, market = excluded.market""", rows)
        cursor.executemany(
            """insert into core.bond (bond_code, name, stock_id, issue_date, maturity_date, conversion_start_date,
                 conversion_end_date, issue_amount, coupon_rate, is_secured, guarantor, conversion_price_known_through, source_id)
               values (%(code)s, %(name)s, %(stock_id)s, %(issue_date)s, %(maturity_date)s, %(conversion_start)s,
                 %(conversion_end)s, %(issue_amount)s, %(coupon_rate)s, %(is_secured)s, %(guarantor)s, %(known_through)s, %(source)s)
               on conflict (bond_code) do update set name = excluded.name, stock_id = excluded.stock_id,
                 maturity_date = excluded.maturity_date, conversion_start_date = excluded.conversion_start_date,
                 conversion_end_date = excluded.conversion_end_date, issue_amount = excluded.issue_amount,
                 coupon_rate = excluded.coupon_rate, is_secured = excluded.is_secured, guarantor = excluded.guarantor,
                 delisted_date = null, delist_reason = null
               where core.bond.source_id = excluded.source_id""", rows)
        cursor.executemany(
            """insert into core.conversion_price (bond_code, effective_date, price, reason, source_id)
               values (%(code)s, %(issue_date)s, %(conversion_price)s, 'issue', %(source)s)
               on conflict (bond_code, effective_date) do update set price = excluded.price
               where core.conversion_price.source_id = excluded.source_id""",
            [row for row in rows if row["conversion_price"]])
        cursor.executemany(
            """insert into core.bond_balance (bond_code, as_of_date, outstanding_amount, source_id)
               values (%(code)s, %(as_of)s, %(outstanding)s, %(source)s)
               on conflict (bond_code, as_of_date) do update set outstanding_amount = excluded.outstanding_amount
               where core.bond_balance.source_id = excluded.source_id""", rows)
        # 來源只列一個賣回日。已過的保留，未到的以最新一份為準
        cursor.execute("delete from core.put_schedule where bond_code = any(%s) and put_date > %s and source_id = %s",
                       ([bond.code for bond in bonds], data_date, "tpex_cb_issuance"))
        cursor.executemany(
            """insert into core.put_schedule (bond_code, put_date, put_price, source_id)
               values (%(code)s, %(put_date)s, %(put_price)s, %(source)s)
               on conflict (bond_code, put_date) do update set put_price = excluded.put_price
               where core.put_schedule.source_id = excluded.source_id""",
            [row for row in rows if row["put_date"]])


def mark_delisted(conn, listed, data_date):
    """曾在來源裡、這一份卻沒有的債券。日期是第一次發現消失的資料日期，實際下櫃可能更早。"""
    missing = conn.execute(
        """select bond_code, count(*) over () as missing,
                  (select count(*) from core.bond where source_id = 'tpex_cb_issuance' and delisted_date is null) as total
           from core.bond
           where source_id = 'tpex_cb_issuance' and delisted_date is null
             and issue_date <= %s and not bond_code = any(%s)""",
        (data_date, listed)).fetchall()
    if not missing:
        return
    if missing[0]["missing"] > max(MAX_DELISTED * missing[0]["total"], 1):
        raise BadData(f"{data_date} 一次少了 {missing[0]['missing']} 檔可轉債，來源可能不完整")
    conn.execute(
        """update core.bond set delisted_date = greatest(least(maturity_date, %(day)s), issue_date),
             delist_reason = case when maturity_date <= %(day)s then 'matured' end
           where bond_code = any(%(codes)s)""",
        {"day": data_date, "codes": [row["bond_code"] for row in missing]})


def rebuild_events(conn):
    source = "tpex_cb_issuance"
    conn.execute("delete from core.bond_event where source_id = %s", (source,))
    conn.execute(
        """insert into core.bond_event (bond_code, event_type, start_date, note, source_id)
           select bond_code, 'listing', issue_date, null, source_id from core.bond where source_id = %(source)s
           union all
           select bond_code, 'maturity', maturity_date, null, source_id from core.bond
           where source_id = %(source)s and (delisted_date is null or delist_reason = 'matured')
           union all
           select bond_code, 'delisting', delisted_date, '自發行資料移除，實際下櫃日可能較早', source_id from core.bond
           where source_id = %(source)s and delisted_date is not null
           union all
           select p.bond_code, 'put', p.put_date, '賣回價 ' || trim_scale(p.put_price) || ' 元', p.source_id
           from core.put_schedule p join core.bond b using (bond_code)
           where p.source_id = %(source)s and (b.delisted_date is null or p.put_date < b.delisted_date)
           on conflict (bond_code, event_type, start_date) do nothing""",
        {"source": source})


def stocks_without(conn, table):
    """剛加入的發行公司還沒有資料，要回頭從所有存檔補齊。"""
    return [row["stock_id"] for row in conn.execute(
        sql.SQL("select stock_id from core.stock s where not exists (select from {} t where t.stock_id = s.stock_id)")
        .format(sql.Identifier("core", table)))]


def load_quotes(conn, everything):
    stocks = [row["stock_id"] for row in conn.execute("select stock_id from core.stock")]
    new = stocks_without(conn, "stock_daily_price")
    pending = snapshots(conn, ["quotes_"], everything=everything)
    succeeded = each_snapshot(conn, pending, lambda snapshot, report: save_quotes(conn, snapshot, stocks, report), source_of)
    if new:
        done = {snapshot["snapshot_id"] for snapshot in pending}
        for snapshot in snapshots(conn, ["quotes_"], everything=True):
            if snapshot["snapshot_id"] in done:
                continue
            try:
                with conn.transaction():
                    save_quotes(conn, snapshot, new, Report())
            except BAD_CONTENT:
                pass  # 第一次處理時已經記為失敗
    return succeeded


def source_of(snapshot):
    if snapshot["dataset"] == "cb_issuance":
        return "tpex_cb_issuance"
    kind, market = snapshot["dataset"].split("_")[:2]
    return f"{market}_quotes" if kind == "quotes" else f"{market}_financials"


def save_quotes(conn, snapshot, stocks, report):
    rows = conn.execute(
        """select q from archive.open_data_snapshot, json_array_elements(body) q
           where snapshot_id = %s and coalesce(q->>'Code', q->>'SecuritiesCompanyCode') = any(%s)""",
        (snapshot["snapshot_id"], stocks)).fetchall()
    quotes = [report.parse(parse_quote, row["q"], row["q"].get("Code") or row["q"].get("SecuritiesCompanyCode"))
              for row in rows]
    with conn.cursor() as cursor:
        cursor.executemany(
            """insert into core.stock_daily_price (stock_id, trade_date, open, high, low, close, volume, source_id)
               values (%s, %s, %s, %s, %s, %s, %s, %s)
               on conflict (stock_id, trade_date) do update set open = excluded.open, high = excluded.high,
                 low = excluded.low, close = excluded.close, volume = excluded.volume
               where core.stock_daily_price.source_id = excluded.source_id""",
            [(q.stock_id, q.trade_date, q.open, q.high, q.low, q.close, q.volume, source_of(snapshot))
             for q in quotes if q])


def load_financials(conn, everything):
    """資產負債表與損益表分開存檔，所以每次都由所有存檔重新配對，在同一個交易裡寫入。"""
    kinds = ["balance_", "income_"]
    pending = {snapshot["snapshot_id"] for snapshot in snapshots(conn, kinds, everything=everything)}
    if not pending and not stocks_without(conn, "company_financial"):
        return True
    stocks = [row["stock_id"] for row in conn.execute("select stock_id from core.stock")]
    # (公司, 年, 季) -> (數字, 第一次出現的日期, 來源)
    found = {"balance": {}, "income": {}}
    reports, failures = [], []
    for snapshot in snapshots(conn, kinds, everything=True):
        report = Report()
        try:
            parsed = read_reports(conn, snapshot, stocks, report)
            check(snapshot, report)
        except BAD_CONTENT as error:
            failures.append((snapshot, error))
            continue
        reports.append((snapshot, report))
        numbers = found[snapshot["dataset"].split("_")[0]]
        for key, values in parsed:
            if key not in numbers or numbers[key][0] != values:
                numbers[key] = (values, snapshot["fetched_on"], source_of(snapshot))

    empty = {"revenue": None, "operating_income": None, "net_income": None}
    records = []
    for key, (balance, seen, source) in found["balance"].items():
        income, income_seen, _ = found["income"].get(key, (empty, seen, source))
        stock_id, year, quarter = key
        records.append({"stock_id": stock_id, "year": year, "quarter": quarter, "source": source,
                        "published": max(seen, income_seen), **balance, **income})
    with conn.transaction(), conn.cursor() as cursor:
        cursor.executemany(
            """insert into core.company_financial (stock_id, fiscal_year, fiscal_quarter, published_date, total_assets,
                 total_liabilities, current_assets, current_liabilities, revenue, operating_income, net_income, source_id)
               values (%(stock_id)s, %(year)s, %(quarter)s, %(published)s, %(total_assets)s, %(total_liabilities)s,
                 %(current_assets)s, %(current_liabilities)s, %(revenue)s, %(operating_income)s, %(net_income)s, %(source)s)
               on conflict (stock_id, fiscal_year, fiscal_quarter) do update set published_date = excluded.published_date,
                 total_assets = excluded.total_assets, total_liabilities = excluded.total_liabilities,
                 current_assets = excluded.current_assets, current_liabilities = excluded.current_liabilities,
                 revenue = excluded.revenue, operating_income = excluded.operating_income, net_income = excluded.net_income
               where core.company_financial.source_id = excluded.source_id""", records)
        for snapshot, report in reports:
            if snapshot["snapshot_id"] in pending:
                finish(conn, snapshot, report, source_of)
        failures = [item for item in failures if item[0]["snapshot_id"] in pending]
        for snapshot, error in failures:
            fail(conn, snapshot, error, source_of)
    return not failures


def read_reports(conn, snapshot, stocks, report):
    kind, _, industry = snapshot["dataset"].split("_")
    rows = conn.execute(
        """select (select json_object_agg(key, value) from json_each_text(r) where key = any(%s)) as r
           from archive.open_data_snapshot, json_array_elements(body) r
           where snapshot_id = %s and coalesce(r->>'公司代號', r->>'SecuritiesCompanyCode') = any(%s)""",
        (REPORT_KEYS, snapshot["snapshot_id"], stocks)).fetchall()

    def parse(row):
        return report_key(row), parse_balance(row) if kind == "balance" else parse_income(row, industry)

    parsed = [report.parse(parse, row["r"], row["r"].get("公司代號") or row["r"].get("SecuritiesCompanyCode")) for row in rows]
    return [item for item in parsed if item]


def run(conn, *, everything=False):
    """回傳是否全部成功。conn 必須是 autocommit，讓每份存檔各自成為一個交易。"""
    conn.row_factory = dict_row
    save_sources(conn)
    # 三類都要執行，所以不能用 and 串接
    return all([step(conn, everything) for step in (load_bonds, load_quotes, load_financials)])


def main():
    if sys.argv[1:] not in ([], ["--all"]) or not os.environ.get("DATABASE_URL"):
        sys.exit("請設定 DATABASE_URL；要全部重新處理時加上 --all")
    try:
        with psycopg.connect(os.environ["DATABASE_URL"], autocommit=True, connect_timeout=30) as conn:
            succeeded = run(conn, everything=sys.argv[1:] == ["--all"])
    except psycopg.Error as error:
        sys.exit(f"資料庫錯誤 {type(error).__name__}")
    if not succeeded:
        sys.exit(1)


if __name__ == "__main__":
    main()
