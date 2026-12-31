"""保存只提供最新一期的政府開放資料，累積成歷史。

用法：python pipeline/archive_open_data.py <存檔目錄>

原始回應以 gzip 保存，不改內容；manifest.csv 記錄每一份的資料日期、抓取時間與雜湊值。
任何一個來源失敗時，其他來源照常保存，最後以結束代碼 1 回報。
"""

import csv
import gzip
import hashlib
import http.client
import json
import sys
import time
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

TWSE = "https://openapi.twse.com.tw/v1"
TPEX = "https://www.tpex.org.tw/openapi/v1"
DATE_KEYS = ("Date", "出表日期")
FIELDS = ("dataset", "data_date", "fetched_at", "rows", "path", "file_sha256", "content_sha256", "url")
# 最長的連假（農曆春節）約 11 天，超過這個天數沒有新行情就視為來源停止更新
MAX_QUOTE_AGE = timedelta(days=14)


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
    *_reports(),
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


def _read_rows(raw):
    """回傳（資料日期, 去掉日期欄後仍有內容的列）。"""
    try:
        rows = json.loads(raw.decode("utf-8-sig"))
    except ValueError:
        raise BadData(f"回應不是 JSON：{raw[:80]!r}") from None
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise BadData("回應不是資料列清單")
    if not rows:
        return None, []
    date_key = next((k for k in DATE_KEYS if k in rows[0]), None)
    if date_key is None:
        raise BadData(f"找不到日期欄位：{list(rows[0])[:5]}")
    day = max(parse_date(str(r.get(date_key, ""))) for r in rows)
    values = [{k: v for k, v in r.items() if k != date_key} for r in rows]
    return day, [r for r in values if any(str(v).strip() for v in r.values())]


def _content_hash(rows):
    """不受列順序與出表日期影響，用來判斷內容有沒有變。"""
    lines = sorted(json.dumps(r, ensure_ascii=False, sort_keys=True) for r in rows)
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()


def _read_manifest(root, name):
    path = root / "manifest.csv"
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return [r for r in csv.DictReader(f) if r["dataset"] == name]


def save(dataset, raw, root, now):
    """回傳 saved、unchanged 或 empty；內容不能用時丟出 BadData。"""
    day, rows = _read_rows(raw)
    if len(rows) < dataset.min_rows:
        raise BadData(f"只有 {len(rows)} 列，預期至少 {dataset.min_rows} 列")
    if not rows:
        return "empty"
    if dataset.daily and now.date() - day > MAX_QUOTE_AGE:
        raise BadData(f"最新資料停在 {day}")

    history = _read_manifest(root, dataset.name)
    same_day = [r for r in history if r["data_date"] == day.isoformat()]
    previous = same_day if dataset.daily else history
    digest = _content_hash(rows)
    if previous and previous[-1]["content_sha256"] == digest:
        return "unchanged"

    revision = f"_r{len(same_day) + 1}" if same_day else ""
    path = Path(dataset.name, str(day.year), f"{day}{revision}.json.gz")
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_bytes(gzip.compress(raw, mtime=0))

    manifest = root / "manifest.csv"
    is_new = not manifest.exists()
    with manifest.open("a", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        if is_new:
            writer.writerow(FIELDS)
        writer.writerow((dataset.name, day, now.strftime("%Y-%m-%dT%H:%M:%SZ"), len(rows), path.as_posix(),
                         hashlib.sha256(raw).hexdigest(), digest, dataset.url))
    return "saved"


def _open_url(url):
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "open-data-archive"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def fetch(url, open_url=_open_url, sleep=time.sleep):
    for wait in (10, 30, None):
        try:
            return open_url(url)
        except (OSError, http.client.HTTPException):
            if wait is None:
                raise
            sleep(wait)


def _write_readme(datasets, root):
    lines = [
        "# 開放資料存檔", "",
        "由 `main` 分支的 `pipeline/archive_open_data.py` 自動產生，請勿手動修改。",
        "檔案是來源的原始回應（gzip 壓縮的 JSON），清單見 `manifest.csv`。", "",
        "## 資料來源與授權", "",
        "提供機關：金融監督管理委員會證券期貨局（資料由臺灣證券交易所與證券櫃檯買賣中心產製）。", "",
        "此開放資料依政府資料開放授權條款（Open Government Data License）第 1 版進行公眾釋出，"
        "使用者於遵守本條款各項規定之前提下，得利用之。",
        "政府資料開放授權條款：https://data.gov.tw/license", "",
        "| 目錄 | 資料集 | 頁面 |", "| --- | --- | --- |",
        *(f"| `{d.name}` | {d.title} | https://data.gov.tw/dataset/{d.gov_id} |" for d in datasets),
    ]
    (root / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def run(datasets, root, fetch_url, now):
    root.mkdir(parents=True, exist_ok=True)
    _write_readme(datasets, root)
    results = {}
    for dataset in datasets:
        try:
            results[dataset.name] = save(dataset, fetch_url(dataset.url), root, now)
        except (OSError, http.client.HTTPException, BadData) as error:
            results[dataset.name] = f"failed：{error}"
        print(f"{dataset.name}: {results[dataset.name]}", flush=True)
    return results


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)

    def polite_fetch(url):
        time.sleep(2)  # 不要連續密集請求
        return fetch(url)
    results = run(DATASETS, Path(sys.argv[1]), polite_fetch, datetime.now(timezone.utc))
    if any(r.startswith("failed") for r in results.values()):
        sys.exit(1)


if __name__ == "__main__":
    main()
