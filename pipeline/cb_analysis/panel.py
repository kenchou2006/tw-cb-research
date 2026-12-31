"""由每日資料整理出迴歸與機器學習使用的變數。

輸入 daily 每檔債券每個交易日一列，沒有成交的日子也要有一列，欄位：
  bond_code, stock_id, trade_date, close（無成交為 NaN）, high, low, volume（張）, theoretical_price,
  stock_price, stock_adjusted_close, conversion_price, volatility, credit_spread, maturity_date, next_put_date,
  outstanding_ratio, is_secured, debt_ratio, current_ratio, operating_margin, put_pressure
有 amount（成交金額，元）時用它，否則以張數與收盤價估計。
只使用當日與之前的資料。
"""

from __future__ import annotations

import numpy as np
import pandas as pd

LIQUIDITY_DAYS = 60
MOMENTUM_DAYS = 60
# 沒有賣回日，或賣回日在這個年數以後，視為相同
MAX_YEARS_TO_PUT = 3.0
FACE_PER_LOT = 100_000

# 理論價本身的輸入，和偏誤可能有機械性的關聯，要與其他變數分開解讀
MODEL_INPUTS = ("moneyness", "volatility", "credit_spread", "years_to_maturity", "years_to_put")
OTHER_FACTORS = (
    "untraded_ratio",
    "log_amount",
    "amihud",
    "debt_ratio",
    "current_ratio",
    "operating_margin",
    "is_secured",
    "outstanding_ratio",
    "put_pressure",
    "momentum",
)


def build(daily: pd.DataFrame) -> pd.DataFrame:
    if daily.duplicated(["bond_code", "trade_date"]).any():
        raise ValueError("同一檔債券同一天有兩列")
    data = daily.sort_values(["bond_code", "trade_date"], ignore_index=True)
    data["deviation"] = data["close"] / data["theoretical_price"] - 1
    data["moneyness"] = np.log(data["stock_price"] / data["conversion_price"])
    today = pd.to_datetime(data["trade_date"])
    data["years_to_maturity"] = (pd.to_datetime(data["maturity_date"]) - today).dt.days / 365
    to_put = (pd.to_datetime(data["next_put_date"]) - today).dt.days / 365
    data["years_to_put"] = to_put.fillna(MAX_YEARS_TO_PUT).clip(upper=MAX_YEARS_TO_PUT)
    data["is_secured"] = data["is_secured"].astype(float)

    by_bond = data.groupby("bond_code", sort=False)

    def trailing(values: pd.Series, how: str, minimum: int) -> pd.Series:
        rolled = values.groupby(data["bond_code"], sort=False).rolling(LIQUIDITY_DAYS, min_periods=minimum)
        return getattr(rolled, how)().droplevel(0).sort_index()

    traded = data["close"].notna()
    amount = data["volume"] * data["close"] / 100 * FACE_PER_LOT
    if "amount" in data:
        amount = data["amount"].astype(float).fillna(amount)
    amount = amount.where(traded, 0.0).fillna(0.0)
    data["untraded_ratio"] = trailing(1.0 - traded, "mean", 20)
    data["log_amount"] = np.log1p(trailing(amount, "mean", 20))
    # 兩次成交之間的報酬除以當日成交金額（百萬元）；中間隔了幾天也算一次
    previous = data["close"].where(traded).groupby(data["bond_code"], sort=False).ffill()
    previous = previous.groupby(data["bond_code"], sort=False).shift()
    impact = (data["close"] / previous - 1).abs() / (amount.where(amount > 0) / 1e6)
    # 分布極右偏，取對數後才不會由少數幾檔決定結果
    data["amihud"] = np.log1p(trailing(impact, "mean", 10) * 1e4)
    data["momentum"] = by_bond["stock_adjusted_close"].transform(lambda s: s / s.shift(MOMENTUM_DAYS) - 1)
    return data


def main_sample(panel: pd.DataFrame) -> pd.DataFrame:
    """主分析只用有成交、有理論價，且股價還沒達到贖回條件的觀察值。"""
    keep = panel["deviation"].notna()
    if "call_condition_met" in panel:
        keep &= ~panel["call_condition_met"].fillna(False).astype(bool)
    return panel[keep]
