"""用訓練好的模型算一檔可轉債，並和公式比較。百分比直接填數字，例如 35 表示 35%。

python -m price_model.price_one --stock 47.5 --conversion-price 50 --volatility 35 --rate 1.5 --spread 2 \\
    --years 2.5 --put-years 1 --put-price 101
"""

from __future__ import annotations

import argparse
import time
from collections.abc import Sequence

import numpy as np

from cb_pricing import price_bond

from .contracts import COLUMNS, outside_range, to_bond
from .model import PriceModel
from .settings import LIMITS

NAMES = dict(zip(COLUMNS, (
    "轉換價值", "波動度", "無風險利率", "信用利差", "剩餘年限", "到期還本金額", "距離賣回日", "賣回價", "距離開始轉換", "已達標天數",
), strict=True))  # fmt: skip

PERCENTAGES = ("volatility", "risk_free_rate", "credit_spread")


def parse_row(arguments: Sequence[str] | None = None) -> np.ndarray:
    parser = argparse.ArgumentParser(description="用模型與公式各算一次理論價")
    parser.add_argument("--stock", type=float, required=True, help="目前股價")
    parser.add_argument("--conversion-price", type=float, required=True, help="轉換價")
    parser.add_argument("--volatility", type=float, required=True, help="股價年波動度（%%）")
    parser.add_argument("--rate", type=float, default=1.5, help="無風險利率（%%）")
    parser.add_argument("--spread", type=float, required=True, help="信用利差（%%）")
    parser.add_argument("--years", type=float, required=True, help="距離到期幾年")
    parser.add_argument("--redemption", type=float, default=100.0, help="到期還本金額（面額 100 元）")
    parser.add_argument("--put-years", type=float, default=0.0, help="距離賣回日幾年；沒有賣回權就不填")
    parser.add_argument("--put-price", type=float, default=0.0, help="賣回價；沒有賣回權就不填")
    parser.add_argument("--lock-years", type=float, default=0.0, help="距離開始轉換幾年；已可轉換就不填")
    parser.add_argument("--days-met", type=int, default=0, help="股價已連續幾天達轉換價的 130%%")
    a = parser.parse_args(arguments)
    if bool(a.put_years) != bool(a.put_price):
        parser.error("--put-years 與 --put-price 要一起填")
    return np.array([
        100 * a.stock / a.conversion_price, a.volatility / 100, a.rate / 100, a.spread / 100, a.years,
        a.redemption, a.put_years, a.put_price, a.lock_years, a.days_met,
    ])  # fmt: skip


def price_one(model: PriceModel, row: np.ndarray) -> dict:
    problems = [COLUMNS[i] for i in np.nonzero(outside_range(row[None])[0])[0]]
    started = time.perf_counter()
    formula = price_bond(*to_bond(row)).price
    middle = time.perf_counter()
    predicted = float(model.predict(row[None])[0])
    finished = time.perf_counter()
    return {
        "usable": not problems, "problems": problems, "formula": formula, "model": predicted,
        "formula_ms": (middle - started) * 1000, "model_ms": (finished - middle) * 1000,
    }  # fmt: skip


def main() -> None:
    from .train import MODEL_FILE

    row = parse_row()
    result = price_one(PriceModel.load(MODEL_FILE), row)
    print(f"公式的理論價：{result['formula']:.2f} 元（{result['formula_ms']:.0f} 毫秒）")
    if result["usable"]:
        print(f"模型的預測：　{result['model']:.2f} 元（{result['model_ms']:.1f} 毫秒）")
        print(f"相差：　　　　{result['model'] - result['formula']:+.2f} 元")
        return
    print("模型沒有學過這種情況，請用公式的結果：")
    for name in result["problems"]:
        scale, unit = (100, "%") if name in PERCENTAGES else (1, "")
        value, low, high = (f"{scale * x:g}{unit}" for x in (row[COLUMNS.index(name)], *LIMITS[name]))
        print(f"- {NAMES[name]}是 {value}，教材範圍是 {low} 到 {high}")


if __name__ == "__main__":
    main()
