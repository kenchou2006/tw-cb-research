"""每月依偏誤分五組的後續報酬，只做多。"""

from __future__ import annotations

import numpy as np
import pandas as pd

from .convergence import add_future

# 證券商買賣可轉債的手續費上限，單邊；賣出可轉債目前免徵證券交易稅
FEE = 0.001425
GROUPS = 5
SPREAD_DAYS = 60


def estimated_spread(panel: pd.DataFrame) -> pd.Series:
    """用收盤、最高與最低價估計的買賣價差比率（Abdi 與 Ranaldo，2017），取過去 60 個交易日。

    相鄰兩天都有成交才能計算；估計值為負時依原文設為 0。
    """
    data = panel.sort_values(["bond_code", "trade_date"])
    close, middle = np.log(data["close"]), (np.log(data["high"]) + np.log(data["low"])) / 2
    # 用前一天的收盤價，與前一天、當天的高低價中點
    by = data["bond_code"]
    before, middle_before = close.groupby(by).shift(), middle.groupby(by).shift()
    product = 4 * (before - middle_before) * (before - middle)
    mean = product.groupby(by).rolling(SPREAD_DAYS, min_periods=10).mean().droplevel(0)
    return np.sqrt(mean.clip(lower=0)).reindex(panel.index)


def month_ends(panel: pd.DataFrame) -> np.ndarray:
    """每月最後一個交易日；最後一個月可能還沒結束，不列入。"""
    days = pd.Series(np.sort(panel["trade_date"].unique()))
    months = pd.to_datetime(days).dt.to_period("M")
    return days.groupby(months).max().to_numpy()[:-1]


def sort_returns(panel: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """每個月底、每組的平均報酬。第 1 組偏誤最低。

    欄位：trade_date, quintile, gross_return, net_return, bonds, missing_share（持有期滿找不到成交價的比例）。
    成本為買賣兩次的手續費與各半個價差；價差無法估計時，用當天其他債券的中位數。
    """
    data = add_future(panel, horizon, ["close"])
    data["spread"] = estimated_spread(panel)
    data = data[data["trade_date"].isin(month_ends(panel)) & data["deviation"].notna()].copy()
    # 期滿日超出資料範圍的月份還不能計算
    data = data[data["day"] + horizon < panel["trade_date"].nunique()]
    sizes = data.groupby("trade_date")["deviation"].transform("size")
    data = data[sizes >= GROUPS]
    if data.empty:
        raise ValueError("沒有足夠的月份或債券可以分組")
    rank = data.groupby("trade_date")["deviation"].rank(method="first") - 1
    data["quintile"] = (rank * GROUPS // sizes[data.index]).astype(int) + 1
    data["gross_return"] = data["future_close"] / data["close"] - 1
    spread = data["spread"].fillna(data.groupby("trade_date")["spread"].transform("median")).fillna(0.0)
    data["net_return"] = (1 + data["gross_return"]) * (1 - FEE - spread / 2) / (1 + FEE + spread / 2) - 1
    grouped = data.groupby(["trade_date", "quintile"])
    return grouped.agg(
        gross_return=("gross_return", "mean"),
        net_return=("net_return", "mean"),
        bonds=("gross_return", "count"),
        missing_share=("gross_return", lambda r: r.isna().mean()),
    ).reset_index()


def summarize(months: pd.DataFrame) -> pd.DataFrame:
    """各組的跨月平均；每個月權重相同。"""
    return months.groupby("quintile").agg(
        gross_return=("gross_return", "mean"),
        net_return=("net_return", "mean"),
        months=("trade_date", "nunique"),
        missing_share=("missing_share", "mean"),
    )
