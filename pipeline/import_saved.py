"""把先前手動保存的開放資料檔匯入 archive，補上每日存檔開始前的資料。

用法：
  python pipeline/import_saved.py 資料夾 --check              只檢查檔案，不連資料庫
  DATABASE_URL=... python pipeline/import_saved.py 資料夾      檢查後匯入

資料夾裡要有 manifest.jsonl（每行一個 dataset、data_date、fetched_at、row_count、content_sha256、url），
以及「dataset_data_date.json.gz」的來源原文（來源是 CSV 時是 .csv.gz）。列數、日期或雜湊不符時，全部不匯入。
資料庫已經有同一天或更新的版本時略過，重複執行也不會多存。補的日期比資料庫裡的舊時，匯入後要用
load_open_data.py --all 與 load_events.py --all 依日期重新整理。
"""

from __future__ import annotations

import gzip
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path

import psycopg

from archive_open_data import DATASETS, BadData, check, save

BY_NAME = {dataset.name: dataset for dataset in DATASETS}


def read(folder: Path) -> list[tuple]:
    """回傳（來源, 內容, 抓取時間）。任何一份不符就丟出 BadData。"""
    items = []
    for line in (folder / "manifest.jsonl").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        entry = json.loads(line)
        name, day = entry["dataset"], date.fromisoformat(entry["data_date"])
        dataset, fetched_at = BY_NAME.get(name), datetime.fromisoformat(entry["fetched_at"])
        if dataset is None:
            raise BadData(f"不認得的資料：{name}")
        snapshot = check(dataset, gzip.decompress((folder / f"{name}_{day}.{'csv' if dataset.csv else 'json'}.gz").read_bytes()), fetched_at)
        found = snapshot and (snapshot.data_date, snapshot.row_count, snapshot.content_sha256)
        if found != (day, entry["row_count"], entry["content_sha256"]):
            raise BadData(f"{name} {day} 的內容與 manifest.jsonl 不符")
        items.append((dataset, snapshot, fetched_at))
    return items


def run(conn, items) -> dict[str, str]:
    results = {}
    with conn.transaction():
        for dataset, snapshot, fetched_at in items:
            # 財報與發行資料是目前狀態，舊的不能蓋過新的；行情與事件（除權息、重大訊息等）每天各自獨立，中間缺的要補
            independent = dataset.daily or not dataset.dated
            newer = conn.execute(
                "select exists (select from archive.open_data_snapshot where dataset = %s and (data_date = %s or (not %s and data_date > %s)))",
                (dataset.name, snapshot.data_date, independent, snapshot.data_date),
            ).fetchone()[0]
            results[dataset.name] = "已有，略過" if newer else save(conn, dataset, snapshot, fetched_at)
    return results


def main():
    arguments = [a for a in sys.argv[1:] if a != "--check"]
    only_check = "--check" in sys.argv[1:]
    if len(arguments) != 1 or not (only_check or os.environ.get("DATABASE_URL")):
        sys.exit("用法：DATABASE_URL=... python pipeline/import_saved.py 資料夾 [--check]")
    try:
        items = read(Path(arguments[0]))
    except (OSError, ValueError, KeyError, BadData) as error:
        sys.exit(f"檔案有問題，沒有匯入：{error}")
    print(f"檢查通過，共 {len(items)} 份", flush=True)
    if only_check:
        return
    try:
        with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=30) as conn:
            for name, result in run(conn, items).items():
                print(f"{name}: {result}", flush=True)
    except psycopg.Error as error:
        sys.exit(f"資料庫錯誤 {type(error).__name__}")


if __name__ == "__main__":
    main()
