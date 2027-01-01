"""換一個理論價公式後，理論價、偏誤與結論差多少。

輸入 pairs 每檔債券每個交易日一列，只含兩個公式都有理論價的日子，欄位：
  bond_code, trade_date, main（主要公式的理論價）, second（第二個公式的理論價）,
  conversion_value（轉換價值，每百元面額）, call_condition_met, close（無成交為 NaN）
"""

from __future__ import annotations

import numpy as np
import pandas as pd

# 一天少於這麼多檔時，排序沒有意義
MIN_BONDS = 5


def price_differences(pairs: pd.DataFrame) -> pd.DataFrame:
    """第二個公式減主要公式（每百元面額），全部與依轉換價值分組。"""
    value = pairs["conversion_value"]
    groups = {
        "全部": pairs,
        "轉換價值低於 90 元": pairs[value < 90],
        "轉換價值 90 至 110 元": pairs[(value >= 90) & (value <= 110)],
        "轉換價值高於 110 元": pairs[value > 110],
    }
    rows = {}
    for name, data in groups.items():
        if data.empty:
            continue
        difference = data["second"] - data["main"]
        low, high = difference.quantile([0.05, 0.95])
        rows[name] = {"rows": len(data), "bonds": data["bond_code"].nunique(), "mean": difference.mean(), "low": low, "high": high,
                      "largest": difference.abs().max()}  # fmt: skip
    return pd.DataFrame.from_dict(rows, orient="index")


def deviations(pairs: pd.DataFrame) -> pd.DataFrame:
    """兩個公式各自的偏誤與相差多少。和主分析一樣，只用有成交且未達贖回條件的日子。"""
    called = pairs["call_condition_met"].eq(True)
    used = pairs[pairs["close"].notna() & ~called]
    main, second = (used["close"] / used[name] - 1 for name in ("main", "second"))
    return used[["bond_code", "trade_date"]].assign(main=main, second=second, difference=second - main)


def same_direction(data: pd.DataFrame) -> float:
    """兩個公式的偏誤正負號相同的比例。"""
    return float((np.sign(data["main"]) == np.sign(data["second"])).mean())


def rank_correlation(data: pd.DataFrame) -> tuple[float, int]:
    """（每天各債券偏誤排序的相關係數平均, 天數）。"""
    found = []
    for _, day in data.groupby("trade_date"):
        ranks = day[["main", "second"]].rank()
        if len(day) >= MIN_BONDS and (ranks.nunique() > 1).all():
            found.append(ranks["main"].corr(ranks["second"]))
    return (float(np.mean(found)) if found else float("nan")), len(found)


def verdict(main: tuple[float, float, float], second: tuple[float, float, float]) -> str:
    """比較兩個（係數, 下限, 上限）。信賴區間不含 0 才算看得出方向。"""
    clear = [low > 0 or high < 0 for _, low, high in (main, second)]
    if all(clear):
        return "方向一致" if (main[0] > 0) == (second[0] > 0) else "方向相反"
    if any(clear):
        return f"只有{'主要' if clear[0] else '第二個'}公式看得出方向"
    return "兩個公式都看不出方向"
