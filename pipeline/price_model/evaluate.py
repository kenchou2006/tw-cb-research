"""用訓練時沒看過的合約檢查模型：準不準、哪裡不準、快多少、合不合理。

python -m price_model.evaluate
python -m price_model.evaluate --issuance 發行資料.json.gz    # 另外用實際流通中債券的年限與賣回條款檢查
"""

from __future__ import annotations

import argparse
import gzip
import json
import time
from collections.abc import Callable
from datetime import date
from multiprocessing import Pool
from pathlib import Path

import numpy as np

from cb_pricing import price_bond

from .contracts import COLUMNS, TRIGGER, TRIGGER_DAYS, outside_range, to_bond
from .make_data import FOLDER, load_data
from .model import PriceModel
from .settings import LIMITS
from .train import MODEL_FILE

AT = {name: i for i, name in enumerate(COLUMNS)}


def error_summary(predicted: np.ndarray, actual: np.ndarray) -> dict[str, float]:
    """單位是元／面額 100 元。bias 是平均高估多少，正負會互相抵消。"""
    error = predicted - actual
    size = np.abs(error)
    return {
        "median": float(np.median(size)), "mean": float(size.mean()), "p95": float(np.quantile(size, 0.95)),
        "p99": float(np.quantile(size, 0.99)), "worst": float(size.max()), "bias": float(error.mean()),
    }  # fmt: skip


def show(title: str, predicted: np.ndarray, actual: np.ndarray) -> None:
    s = error_summary(predicted, actual)
    print(f"| {title} | {len(actual)} | {s['median']:.3f} | {s['mean']:.3f} | {s['p95']:.2f} | {s['p99']:.2f} | "
          f"{s['worst']:.2f} | {s['bias']:+.3f} |")  # fmt: skip


def header(title: str) -> None:
    print(f"\n## {title}\n\n| 情況 | 筆數 | 中位數 | 平均 | 95% 以內 | 99% 以內 | 最差 | 平均高估 |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- |")


def formula_price(row: np.ndarray) -> float:
    return price_bond(*to_bond(row)).price


def formula_prices(rows: np.ndarray) -> np.ndarray:
    with Pool() as pool:
        return np.array(pool.map(formula_price, rows, chunksize=8))


def groups(rows: np.ndarray) -> dict[str, np.ndarray]:
    value, days = rows[:, AT["conversion_value"]], rows[:, AT["days_met"]]
    has_put, put_time = rows[:, AT["put_price"]] > 0, rows[:, AT["put_time"]]
    years = rows[:, AT["maturity"]]
    return {
        "轉換價值低於 80": value < 80,
        "轉換價值 80 到 120": (value >= 80) & (value < 120),
        "轉換價值 120 到 130（快到贖回門檻）": (value >= 120) & (value < TRIGGER),
        "高於門檻，已達標 0 到 23 天": (value >= TRIGGER) & (days < 24),
        "高於門檻，已達標 24 到 28 天": (value >= TRIGGER) & (days >= 24) & (days < 29),
        "高於門檻，已達標 29 天": (value >= TRIGGER) & (days == 29),
        "賣回日在 1 個月內": has_put & (put_time < 1 / 12),
        "賣回日在 1 到 6 個月": has_put & (put_time >= 1 / 12) & (put_time < 0.5),
        "沒有賣回權": ~has_put,
        "剩餘不到半年": years < 0.5,
        "剩餘 3 年以上": years >= 3,
        "還不能轉換": rows[:, AT["lock"]] > 0,
    }


def broken_rules(price: Callable[[np.ndarray], np.ndarray], rows: np.ndarray, tolerance: float = 0.01) -> dict[str, int]:
    """每條規則違反幾次。容許 tolerance 元的計算誤差。"""
    base = price(rows)
    higher_stock, wider_spread = rows.copy(), rows.copy()
    higher_stock[:, AT["conversion_value"]] *= 1.02
    wider_spread[:, AT["credit_spread"]] += 0.01
    return {
        "股價上漲 2%，價格下跌": int((price(higher_stock) < base - tolerance).sum()),
        "利差增加 1 個百分點，價格上升": int((price(wider_spread) > base + tolerance).sum()),
    }


def rule_rows(rows: np.ndarray, count: int, rng: np.random.Generator) -> np.ndarray:
    """抽出改動後仍在教材範圍內、且沒有跨過贖回門檻的合約。"""
    value = rows[:, AT["conversion_value"]]
    same_side = (value >= TRIGGER) | (value * 1.02 < TRIGGER)
    fits = (value * 1.02 <= LIMITS["conversion_value"][1]) & (rows[:, AT["credit_spread"]] + 0.01 <= LIMITS["credit_spread"][1])
    return rows[rng.choice(np.nonzero(same_side & fits)[0], count, replace=False)]


# 每次只把一欄推到教材範圍外，其他條款維持在範圍內
BEYOND = {
    "波動度 90% 到 120%": ("volatility", 0.90, 1.20),
    "信用利差 8% 到 12%": ("credit_spread", 0.08, 0.12),
    "剩餘 5 到 7 年": ("maturity", 5.0, 7.0),
    "轉換價值 200 到 260": ("conversion_value", 200.0, 260.0),
    "無風險利率 3% 到 5%": ("risk_free_rate", 0.03, 0.05),
}


def real_terms(path: Path, as_of: date, rng: np.random.Generator) -> np.ndarray:
    """流通中可轉債的實際年限、賣回日與開始轉換日；股價、波動度與利差沒有逐檔資料，仍是隨機的。"""

    def years(text: str) -> float | None:
        return (date(int(text[:4]), int(text[4:6]), int(text[6:])) - as_of).days / 365 if text.strip() else None

    rows = []
    for item in json.loads(gzip.decompress(path.read_bytes())):
        maturity = years(item["MaturityDate"])
        if item["Currency"] != "1" or float(item["CouponRate"]) or maturity is None:
            continue
        put, start = years(item["PutOptionDate"]), years(item["Conversion/ExchangePeriodStartDate"])
        put_price = float(item["PutOptionPrice"])
        future_put = put is not None and put > 0 and put_price > 0 and put < maturity
        value = float(np.exp(rng.uniform(np.log(40), np.log(160))))
        rows.append([
            value, rng.uniform(0.2, 0.7), 0.015, rng.uniform(0.005, 0.05), maturity, 100.0,
            put if future_put else 0.0, put_price if future_put else 0.0, max(start or 0.0, 0.0), 0.0,
        ])  # fmt: skip
    return np.array(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="檢查訓練好的模型")
    parser.add_argument("--issuance", type=Path, help="保存的可轉債發行資料（JSON，gzip 壓縮）")
    parser.add_argument("--as-of", type=date.fromisoformat, default=date(2026, 12, 31), help="發行資料的日期")
    args = parser.parse_args()
    model, rng = PriceModel.load(MODEL_FILE), np.random.default_rng(0)
    data = load_data(FOLDER / "test.npz")
    rows, prices, deltas = data["rows"], data["prices"], data["deltas"]
    predicted = model.predict(rows)

    print("誤差單位都是元／面額 100 元。")
    header("沒看過的合約")
    show("全部", predicted, prices)
    for title, chosen in groups(rows).items():
        show(title, predicted[chosen], prices[chosen])

    if args.issuance:
        real = real_terms(args.issuance, args.as_of, rng)
        usable = real[~outside_range(real).any(axis=1)]
        header("實際流通中債券的條款，配上隨機的股價、波動度與利差")
        show(f"在教材範圍內（共 {len(real)} 檔）", model.predict(usable), formula_prices(usable))

    header("教材範圍以外（不應該使用）")
    inside = rows[(rows[:, AT["days_met"]] == 0)]
    for title, (name, low, high) in BEYOND.items():
        beyond = inside[rng.choice(len(inside), 200, replace=False)].copy()
        beyond[:, AT[name]] = rng.uniform(low, high, len(beyond))
        show(title, model.predict(beyond), formula_prices(beyond))

    print("\n## 合理性：每條規則抽 400 份合約，違反幾次\n\n| 規則 | 公式 | 模型 |\n| --- | --- | --- |")
    sample = rule_rows(rows, 400, rng)
    by_formula, by_model = broken_rules(formula_prices, sample), broken_rules(model.predict, sample)
    for name, count in by_formula.items():
        print(f"| {name} | {count} | {by_model[name]} |")
    convertible = (rows[:, AT["lock"]] == 0) & (rows[:, AT["days_met"]] < TRIGGER_DAYS)
    below = (predicted < rows[:, 0] - 1e-9) & convertible
    print(f"| 可以轉換時低於轉換價值 | 0 | {int(below.sum())} |")

    step = 0.001
    up, down = rows.copy(), rows.copy()
    up[:, 0], down[:, 0] = rows[:, 0] * (1 + step), rows[:, 0] * (1 - step)
    smooth = np.abs(rows[:, 0] / TRIGGER - 1) > 0.01
    slope = (model.predict(up) - model.predict(down)) / (up[:, 0] - down[:, 0])
    gap = np.abs(slope - deltas)[smooth]
    print(f"\nDelta（轉換價值變動 1 元，價格變動幾元）：平均差 {gap.mean():.3f}，99% 在 {np.quantile(gap, 0.99):.2f} 以內")

    few = rows[rng.choice(len(rows), 60, replace=False)]
    started = time.perf_counter()
    for row in few:
        formula_price(row)
    per_formula = (time.perf_counter() - started) / len(few)
    started = time.perf_counter()
    for row in few:
        model.predict(row[None])
    per_model = (time.perf_counter() - started) / len(few)
    many = np.tile(rows, (max(1, 100_000 // len(rows)), 1))
    started = time.perf_counter()
    model.predict(many)
    per_batch = (time.perf_counter() - started) / len(many)
    # 每份教材的計算時間，用測試合約的平均估計
    cost = float(data["cpu_seconds"]) / len(np.unique(data["groups"])) * model.contracts + model.cpu_seconds
    print(f"""
## 速度（單核心）

| 作法 | 每個價格 |
| --- | --- |
| 公式，一次一檔 | {per_formula * 1000:.0f} 毫秒 |
| 模型，一次一檔 | {per_model * 1000:.2f} 毫秒 |
| 模型，一次 {len(many):,} 檔 | {per_batch * 1000:.4f} 毫秒 |

準備教材（{model.contracts:,} 份合約）與訓練共花 {cost / 60:.0f} 核心分鐘，相當於用公式直接算 {cost / per_formula:,.0f} 次。
要算的次數比這個少時，直接用公式比較快。""")


if __name__ == "__main__":
    main()
