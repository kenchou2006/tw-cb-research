"""股票漲跌時，可轉債跟隨的程度是否不對稱。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .regression import Fit, fit


def paired_returns(panel: pd.DataFrame, *, weekly: bool = False) -> pd.DataFrame:
    """可轉債與股票在同一段期間的報酬，只用兩者都有成交的相鄰兩個交易日（或相鄰兩週的最後一次成交）。"""
    data = panel[["bond_code", "trade_date", "close", "stock_adjusted_close"]].copy()
    if weekly:
        data = data.dropna()
        data["period"] = pd.to_datetime(data["trade_date"]).dt.to_period("W").map(lambda p: p.ordinal)
        data = data.sort_values("trade_date").groupby(["bond_code", "period"], as_index=False).last()
    else:
        data["period"] = np.unique(data["trade_date"], return_inverse=True)[1]
        data = data.dropna()
    data = data.sort_values(["bond_code", "period"], ignore_index=True)
    by = data.groupby("bond_code")
    data["bond_return"] = by["close"].pct_change()
    data["stock_return"] = by["stock_adjusted_close"].pct_change()
    data = data[by["period"].diff() == 1]
    data["up"], data["down"] = data["stock_return"].clip(lower=0), data["stock_return"].clip(upper=0)
    return data


def asymmetry(returns: pd.DataFrame) -> tuple[Fit, pd.Series]:
    """回傳（上漲與下跌的參與程度, 兩者差異的檢定）。差異大於 0 表示跟漲多於跟跌。"""
    both = fit(returns, "bond_return", ["up", "down"])
    data = returns.assign(difference=returns["up"], total=returns["stock_return"])
    # r = b⁻ × 股票報酬 +（b⁺ − b⁻）× 上漲部分
    return both, fit(data, "bond_return", ["total", "difference"]).table().loc["difference"]
