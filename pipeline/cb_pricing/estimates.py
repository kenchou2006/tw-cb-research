"""由股價與財報估計評價需要的波動度與信用利差。"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import NormalDist

from .contracts import TRADING_DAYS_PER_YEAR

_cdf = NormalDist().cdf


@dataclass(frozen=True)
class VolatilityEstimate:
    value: float
    standard_error: float
    returns: int


def historical_volatility(closes: Sequence[float | None]) -> VolatilityEstimate:
    """年化歷史波動度。closes 是逐個交易日的還原收盤價，無成交為 None。"""
    prices = [c for c in closes if c is not None]
    returns = [math.log(b / a) for a, b in zip(prices, prices[1:], strict=False)]
    n = len(returns)
    if n < 2:
        raise ValueError("股價資料不足，無法估計波動度")
    value = math.sqrt(sum(x * x for x in returns) / n * TRADING_DAYS_PER_YEAR)
    if value == 0:
        raise ValueError("股價完全沒有變動，無法估計波動度")
    return VolatilityEstimate(value, value / math.sqrt(2 * n), n)


@dataclass(frozen=True)
class MertonResult:
    asset_value: float
    asset_volatility: float
    # 風險中立違約機率
    default_probability: float
    credit_spread: float


def merton(equity: float, equity_volatility: float, debt: float, risk_free_rate: float, years: float) -> MertonResult:
    """Merton（1974）：把股權視為公司資產的買權，反推資產價值與波動度，再得到負債的信用利差。

    debt 是 years 年後到期的負債面額。實務上這個模型通常會低估利差，只適合作為下限或排序。
    """
    if equity <= 0 or equity_volatility <= 0 or debt < 0 or years <= 0:
        raise ValueError("股權、波動度與年限必須大於 0，負債不可為負")
    if debt == 0:
        return MertonResult(equity, equity_volatility, 0.0, 0.0)
    pv, root = debt * math.exp(-risk_free_rate * years), math.sqrt(years)

    def terms(asset, vol):
        d1 = math.log(asset / pv) / (vol * root) + vol * root / 2
        return d1, d1 - vol * root

    def asset_for(vol):
        """給定資產波動度，用二分法找出讓買權價值等於股權的資產價值。"""
        low, high = equity, equity + pv
        for _ in range(200):
            middle = (low + high) / 2
            d1, d2 = terms(middle, vol)
            if middle * _cdf(d1) - pv * _cdf(d2) < equity:
                low = middle
            else:
                high = middle
            if high - low < 1e-13 * high:
                break
        return (low + high) / 2

    # 隱含的股權波動度隨資產波動度遞增，所以外層也用二分法
    low, high = 0.0, equity_volatility
    for _ in range(200):
        vol = (low + high) / 2
        asset = asset_for(vol)
        if _cdf(terms(asset, vol)[0]) * asset / equity * vol < equity_volatility:
            low = vol
        else:
            high = vol
        if high - low < 1e-13:
            break
    _, d2 = terms(asset, vol)
    # 負債現值 = 資產 − 股權；直接相減在利差很小時會失去精度
    ratio = _cdf(d2) + asset / pv * _cdf(-terms(asset, vol)[0])
    return MertonResult(asset, vol, _cdf(-d2), max(0.0, -math.log(ratio) / years))
