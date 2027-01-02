"""保存只提供最新一期的政府開放資料，累積成歷史。

用法：
  DATABASE_URL=... python pipeline/archive_open_data.py
  python pipeline/archive_open_data.py --dry-run    只檢查來源，不寫入

原文存進 archive.open_data_snapshot（db/migrations/0002_open_data_archive.sql）。
任何一個來源失敗時，其他來源照常保存，最後以結束代碼 1 回報。
"""

import csv
import hashlib
import http.client
import io
import json
import os
import sys
import time
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import psycopg

TWSE = "https://openapi.twse.com.tw/v1"
# 路徑裡的「經研處」要編碼
CBC = "https://www.cbc.gov.tw/public/data/OpenData/%E7%B6%93%E7%A0%94%E8%99%95"
TPEX = "https://www.tpex.org.tw/openapi/v1"
TAIPEI = timezone(timedelta(hours=8))
DATE_KEYS = ("Date", "出表日期")
# 最長的連假（農曆春節）約 11 天，超過這個天數沒有新行情就視為來源停止更新
MAX_QUOTE_AGE = timedelta(days=14)
# 月資料在次月 10 日更新，遇假日順延，所以更新前最舊約 42 天；超過這個天數就視為來源停止更新
MAX_MONTH_AGE = timedelta(days=60)
# Neon 免費方案每個專案 1 GB，滿了就不能再寫入；用掉八成時先提醒
STORAGE_LIMIT_MB = 1024
# 來源大範圍故障時，每個都重試會超過 Actions 的時間上限，連漏存檢查都做不到；超過這個時間後每個來源只試一次
PATIENCE_SECONDS = 30 * 60
# 漏掉的交易日在這個天數內回報為失敗，會寄通知；更早的補不回來，只留提醒，免得每天都失敗
MISSING_ALERT = timedelta(days=7)


class BadData(Exception):
    """來源有回應，但內容不能用。"""


@dataclass(frozen=True)
class Dataset:
    name: str
    title: str
    gov_id: int  # data.gov.tw 的資料集編號
    url: str
    daily: bool = False  # True：每個交易日一份；False：內容有變才存
    min_rows: int = 0
    # False：來源的日期是事件日（例如未來的除息日）或沒有資料日期，改用抓取當天的臺灣日期
    dated: bool = True
    # True：來源是 CSV，轉成同樣的資料列清單後存成 JSON
    csv: bool = False
    # 月資料的年月欄位名稱。資料日期記為那個月的最後一天，每個月各存一份
    month_key: str | None = None

    @property
    def by_period(self):
        """每個交易日或月份各自獨立，不是「目前狀態」。"""
        return self.daily or self.month_key is not None


@dataclass(frozen=True)
class Snapshot:
    data_date: date
    row_count: int
    content_sha256: str
    text: str


def _reports():
    industries = {"ci": "一般業", "basi": "金融業", "bd": "證券期貨業", "fh": "金控業", "ins": "保險業", "mim": "異業"}
    groups = [
        ("income_twse", "上市公司綜合損益表", f"{TWSE}/opendata/t187ap06_L_", (91998, 91995, 91996, 91999, 92000, 92001)),
        ("balance_twse", "上市公司資產負債表", f"{TWSE}/opendata/t187ap07_L_", (94831, 94829, 94830, 94832, 94833, 94834)),
        ("income_tpex", "上櫃公司綜合損益表", f"{TPEX}/mopsfin_t187ap06_O_", (94853, 94850, 94852, 94854, 94855, 94856)),
        ("balance_tpex", "上櫃公司資產負債表", f"{TPEX}/mopsfin_t187ap07_O_", (91967, 91965, 91966, 91968, 91969, 91970)),
    ]
    for name, title, url, ids in groups:
        for (code, industry), gov_id in zip(industries.items(), ids, strict=True):
            yield Dataset(f"{name}_{code}", f"{title}（{industry}）", gov_id, url + code,
                          min_rows=500 if code == "ci" else 0)


DATASETS = [
    Dataset("quotes_twse", "上市個股日成交資訊", 11549, f"{TWSE}/exchangeReport/STOCK_DAY_ALL", daily=True, min_rows=1000),
    Dataset("quotes_tpex", "上櫃股票收盤行情", 11371, f"{TPEX}/tpex_mainboard_quotes", daily=True, min_rows=700),
    Dataset("cb_issuance", "轉（交）換債發行資料", 11406, f"{TPEX}/bond_ISSBD5_data", min_rows=200),
    # 每一檔的月底保管張數與集保戶數。來源不提供歷史，次月更新後就查不到前一期
    Dataset("cb_custody", "可轉換公司債月分析表", 11462, "https://opendata.tdcc.com.tw/getOD.ashx?id=2-8",
            csv=True, min_rows=200, month_key="資料年月"),
    *_reports(),
    # 以下用來還原股價、追蹤轉換價與贖回公告、標記異常期間，都只提供最新一期
    Dataset("exright_twse", "上市股票除權除息預告表", 89748, f"{TWSE}/exchangeReport/TWT48U_ALL", dated=False),
    Dataset("exright_tpex", "上櫃股票除權除息計算結果表", 11633, f"{TPEX}/tpex_exright_daily", dated=False),
    Dataset("exnotice_tpex", "上櫃股票除權除息預告表", 11634, f"{TPEX}/tpex_exright_prepost", dated=False),
    Dataset("news_twse", "上市公司每日重大訊息", 18415, f"{TWSE}/opendata/t187ap04_L", dated=False),
    Dataset("news_tpex", "上櫃公司每日重大訊息", 18418, f"{TPEX}/mopsfin_t187ap04_O", dated=False),
    Dataset("punish_twse", "集中市場處置有價證券", 29082, f"{TWSE}/announcement/punish", dated=False),
    Dataset("punish_tpex", "上櫃處置有價證券資訊", 11396, f"{TPEX}/tpex_disposal_information", dated=False),
    Dataset("notice_twse", "集中市場公布注意累計次數異常", 33999, f"{TWSE}/announcement/notetrans", dated=False),
    Dataset("notice_tpex", "上櫃公布注意股票資訊", 11395, f"{TPEX}/tpex_trading_warning_information", dated=False),
    Dataset("halt_twse", "上市暫停交易證券", 11677, f"{TWSE}/exchangeReport/TWTAWU", dated=False),
    Dataset("index_twse", "發行量加權股價報酬指數", 11871, f"{TWSE}/indicesReport/MFI94U", dated=False),
    Dataset("index_tpex", "櫃買指數與報酬指數", 20219, f"{TPEX}/tpex_reward_index", dated=False),
    Dataset("rates_cbc", "資本市場利率（月）", 10840, f"{CBC}/EG43M01.csv", dated=False, csv=True, min_rows=300),
    Dataset("margin_twse", "上市融資融券餘額", 11680, f"{TWSE}/exchangeReport/MI_MARGN", dated=False),
    Dataset("margin_tpex", "上櫃融券借券賣出餘額", 11632, f"{TPEX}/tpex_margin_sbl", dated=False),
]


def parse_date(text):
    """民國 1151230 或西元 20261230。"""
    try:
        if not text.isdigit() or len(text) not in (7, 8):
            raise ValueError
        year = int(text[:-4]) + (1911 if len(text) == 7 else 0)
        return date(year, int(text[-4:-2]), int(text[-2:]))
    except ValueError:
        raise BadData(f"看不懂的日期：{text!r}") from None


def parse_month(text):
    """民國 11511 或西元 202611，回傳那個月的最後一天。"""
    if len(text) not in (5, 6):
        raise BadData(f"看不懂的年月：{text!r}")
    first = parse_date(text + "01")
    return (first + timedelta(days=31)).replace(day=1) - timedelta(days=1)


def csv_to_json(raw):
    """政府網站的 CSV 可能是 UTF-8 或 Big5。"""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        try:
            text = raw.decode("cp950")
        except UnicodeDecodeError:
            raise BadData(f"看不懂的文字編碼：{raw[:40]!r}") from None
    header, *rows = [row for row in csv.reader(io.StringIO(text)) if any(cell.strip() for cell in row)] or [[]]
    if len(header) < 2 or any(len(row) != len(header) for row in rows):
        raise BadData("CSV 的欄位數不一致")
    names = [name.strip() for name in header]
    return json.dumps([dict(zip(names, map(str.strip, row), strict=True)) for row in rows], ensure_ascii=False).encode()


def _read_rows(raw, *, dated=True, month_key=None):
    """回傳（原文, 資料日期, 有內容的列）。dated 為 False 時不看日期欄，資料日期是 None。"""
    try:
        text = raw.decode("utf-8-sig")
        rows = json.loads(text)
    except ValueError:
        raise BadData(f"回應不是 JSON：{raw[:80]!r}") from None
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise BadData("回應不是資料列清單")
    if not rows:
        return text, None, []
    if not dated:
        return text, None, [r for r in rows if any(str(v).strip() for v in r.values())]
    date_key = next((k for k in ([month_key] if month_key else DATE_KEYS) if k in rows[0]), None)
    if date_key is None:
        raise BadData(f"找不到日期欄位：{list(rows[0])[:5]}")
    days = {(parse_month if month_key else parse_date)(str(r.get(date_key, ""))) for r in rows}
    if month_key and len(days) > 1:
        raise BadData(f"同一份混有 {len(days)} 個月份")
    day = max(days)
    values = [{k: v for k, v in r.items() if k != date_key} for r in rows]
    return text, day, [r for r in values if any(str(v).strip() for v in r.values())]


def _content_hash(rows):
    """不受列順序與出表日期影響，用來判斷內容有沒有變。"""
    lines = sorted(json.dumps(r, ensure_ascii=False, sort_keys=True) for r in rows)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def check(dataset, raw, now):
    """確認內容可用並回傳 Snapshot；來源沒有資料時回傳 None，不能用時丟出 BadData。"""
    text, day, rows = _read_rows(csv_to_json(raw) if dataset.csv else raw,
                                 dated=dataset.dated, month_key=dataset.month_key)
    if len(rows) < dataset.min_rows:
        raise BadData(f"只有 {len(rows)} 列，預期至少 {dataset.min_rows} 列")
    if not rows:
        return None
    if dataset.by_period and now.date() - day > (MAX_MONTH_AGE if dataset.month_key else MAX_QUOTE_AGE):
        raise BadData(f"最新資料停在 {day}")
    return Snapshot(day or now.astimezone(TAIPEI).date(), len(rows), _content_hash(rows), text)


def save(conn, dataset, snapshot, now):
    """與上一份相同時回傳 unchanged，否則新增一列並回傳 saved。"""
    previous = conn.execute(
        """select content_sha256 from archive.open_data_snapshot
           where dataset = %s and (data_date = %s or not %s)
           order by snapshot_id desc limit 1""",
        (dataset.name, snapshot.data_date, dataset.by_period)).fetchone()
    if previous and previous[0] == snapshot.content_sha256:
        return "unchanged"
    conn.execute(
        """insert into archive.open_data_snapshot
             (dataset, data_date, revision, fetched_at, row_count, content_sha256, url, body)
           select %(dataset)s, %(day)s, coalesce(max(revision), 0) + 1, %(now)s, %(rows)s, %(hash)s, %(url)s, %(body)s
           from archive.open_data_snapshot where dataset = %(dataset)s and data_date = %(day)s""",
        {"dataset": dataset.name, "day": snapshot.data_date, "now": now, "rows": snapshot.row_count,
         "hash": snapshot.content_sha256, "url": dataset.url, "body": snapshot.text})
    return "saved"


def _open_url(url):
    # 中央銀行的 CSV 檔不接受只要 JSON 的請求，會回應 406
    accept = "*/*" if any(d.url == url and d.csv for d in DATASETS) else "application/json"
    request = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": "open-data-archive"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def fetch(url, open_url=_open_url, sleep=time.sleep, *, patient=True):
    # 櫃買中心偶爾會連續幾分鐘回應 525；漏掉的交易日補不回來，所以多等幾次
    for wait in (10, 30, 60, 120, None) if patient else (None,):
        try:
            return open_url(url)
        except (OSError, http.client.HTTPException):
            if wait is None:
                raise
            sleep(wait)


def _process(dataset, connect, fetch_url, now):
    snapshot = check(dataset, fetch_url(dataset.url), now)
    if snapshot is None:
        return "empty"
    if connect is None:
        return f"ok ({snapshot.row_count} rows)"
    # 每個來源各自連線並提交，來源回應慢時不佔用連線，中途失敗也不影響已存的資料
    with connect() as conn:
        return save(conn, dataset, snapshot, now)


def run(datasets, connect, fetch_url, now):
    """connect 為 None 時只檢查來源，不寫入。連不上的來源，等其他來源都跑完後再試一次。"""
    results = {}

    def attempt(dataset):
        unreachable = False
        try:
            result = _process(dataset, connect, fetch_url, now)
        except BadData as error:
            result = f"failed：{error}"
        except psycopg.Error as error:
            # 訊息可能含主機與帳號，而 Actions 的紀錄是公開的
            result = f"failed：資料庫錯誤 {type(error).__name__}"
        except (OSError, http.client.HTTPException) as error:
            result, unreachable = f"failed：{error}", True
        results[dataset.name] = result
        print(f"{dataset.name}: {result}", flush=True)
        return unreachable

    for dataset in [dataset for dataset in datasets if attempt(dataset)]:
        attempt(dataset)
    return results


def database_problem(connect):
    """資料庫還不能存檔時，回傳原因與修正方式；可以存檔時回傳 None。不印出主機、資料庫與帳號名稱。"""
    try:
        with connect() as conn:
            table, role = conn.execute(
                """select to_regclass('archive.open_data_snapshot') is not null,
                          exists (select from pg_roles where rolname = 'open_data_writer')"""
            ).fetchone()
            if table:
                conn.execute("select from archive.open_data_snapshot limit 1")
                return None
    except psycopg.errors.InsufficientPrivilege:
        return "這個帳號不能讀寫存檔。OPEN_DATA_DATABASE_URL 要用角色 open_data_writer 的連線字串"
    except psycopg.Error as error:
        # 可能只是暫時連不上，照常進行，由每個來源各自重試
        print(f"::warning::檢查資料庫時發生 {type(error).__name__}，照常存檔", flush=True)
        return None
    if role:
        return ("資料表不在 OPEN_DATA_DATABASE_URL 連到的 database。同一個 branch 已經有 open_data_writer，"
                "所以 SQL 可能是在另一個 database 執行的；請把連線字串換成執行 SQL 的那個 database")
    return ("OPEN_DATA_DATABASE_URL 連到的資料庫還沒有執行過 SQL。請在 Neon 的 SQL Editor 選同一個 project、branch 與 database，"
            "依序執行 db/migrations/ 的所有檔案")


def report_size(connect):
    """印出資料庫大小，快滿時在 Actions 顯示提醒。量不到時只提醒，不影響已存的資料。"""
    try:
        with connect() as conn:
            (size,) = conn.execute("select pg_database_size(current_database())").fetchone()
    except psycopg.Error as error:
        print(f"::warning::無法取得資料庫大小：{type(error).__name__}", flush=True)
        return
    used = size / 1024**2
    print(f"資料庫大小 {used:.0f} MB", flush=True)
    if used > STORAGE_LIMIT_MB * 0.8:
        print(f"::warning::資料庫已用 {used:.0f} MB，免費方案上限是 {STORAGE_LIMIT_MB} MB，滿了就存不進新資料", flush=True)


def missing_days(conn, today):
    """有開市、卻沒有存到行情的日子：[(日期, 資料名稱)]。

    開市日取自報酬指數，它列出當月每個交易日。當天的行情傍晚以後才會公布，所以只檢查今天以前。
    """
    found = conn.execute(
        """select distinct s.data_date, s.dataset from archive.open_data_snapshot s where s.dataset like 'quotes!_%' escape '!'"""
    ).fetchall()
    if not found:
        return []
    # 上櫃的行情比上市早幾小時更新，第一次存檔時兩邊可能差一天，所以各自從自己的第一天算起
    names = ("quotes_twse", "quotes_tpex")
    first = min(day for day, _ in found)
    starts = {name: min((day for day, saved in found if saved == name), default=first) for name in names}
    listed = conn.execute(
        """select distinct r->>'Date' from archive.open_data_snapshot s, json_array_elements(s.body) r
           where s.dataset in ('index_twse', 'index_tpex') and s.data_date >= %s""", (first,)).fetchall()
    # 兩個市場同一天開市，所以另一個市場有行情也算
    open_days = {parse_date(text) for (text,) in listed if text} | {day for day, _ in found}
    saved = set(found)
    return [(day, name) for day in sorted(open_days) for name in names
            if starts[name] <= day < today and (day, name) not in saved]


def report_missing(connect, today):
    """列出漏掉的交易日。最近幾天有漏時回傳 False。"""
    try:
        with connect() as conn:
            missing = missing_days(conn, today)
    except (psycopg.Error, BadData) as error:
        print(f"::warning::無法檢查有沒有漏掉的交易日：{type(error).__name__}", flush=True)
        return True
    recent = False
    for day, name in missing:
        urgent = today - day <= MISSING_ALERT
        recent |= urgent
        # 來源在下一個交易日更新前仍是這一天，還來得及重跑
        print(f"::{'error' if urgent else 'warning'}::{day} 有開市，但沒有存到 {name}", flush=True)
    return not recent


def main():
    if sys.argv[1:] == ["--dry-run"]:
        connect = None
    elif not sys.argv[1:] and os.environ.get("DATABASE_URL"):
        def connect():
            return psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=30)
    else:
        sys.exit("缺少 DATABASE_URL。在 GitHub Actions 請設定 secret OPEN_DATA_DATABASE_URL（見 pipeline/README.md）；只檢查來源請加 --dry-run")

    problem = connect and database_problem(connect)
    if problem:
        # 存不進去就不去抓，避免白白請求來源，也讓原因直接顯示在 Actions 的摘要
        print(f"::error::{problem}", flush=True)
        sys.exit(1)
    started = time.monotonic()

    def polite_fetch(url):
        time.sleep(2)  # 不要連續密集請求
        return fetch(url, patient=time.monotonic() - started < PATIENCE_SECONDS)
    results = run(DATASETS, connect, polite_fetch, datetime.now(timezone.utc))
    complete = True
    if connect:
        report_size(connect)
        complete = report_missing(connect, datetime.now(TAIPEI).date())
    if not complete or any(r.startswith("failed") for r in results.values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
