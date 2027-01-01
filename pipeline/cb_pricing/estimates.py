"""由股價與財報估計評價需要的波動度與信用利差。"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import NormalDist

from .contracts import TRADING_DAYS_PER_YEAR

# 漲跌幅限制 10%；升降單位會讓漲跌停的實際幅度略小於 10%。
# 超過 10% 的變動不是漲跌停，例如上市初期沒有漲跌幅限制。
LIMIT_MOVE = (0.095, 0.1005)

_cdf = NormalDist().cdf


@dataclass(frozen=True)
class VolatilityEstimate:
    value: float
    standard_error: float
    returns: int


def historical_volatility(closes: Sequence[float | None]) -> VolatilityEstimate:
    """年化歷史波動度。closes 是逐個交易日的還原收盤價，無成交為 None。

    無成交或漲跌停的日子，股價還沒完全反映，所以併入下一段：以「各段報酬平方和 ÷ 總天數」估計。
    若逐日計算，無成交會高估波動度，漲跌停會低估。
    """
    squares, spans = [], []
    start = previous = None
    observed = [(day, close) for day, close in enumerate(closes) if close is not None]
    for day, close in observed:
        if start is None:
            start = (day, close)
        else:
            limited = LIMIT_MOVE[0] <= abs(close / previous - 1) <= LIMIT_MOVE[1]
            if not limited or day == observed[-1][0]:
                squares.append(math.log(close / start[1]) ** 2)
                spans.append(day - start[0])
                start = (day, close)
        previous = close
    if len(spans) < 2:
        raise ValueError("股價資料不足，無法估計波動度")
    value = math.sqrt(sum(squares) / sum(spans) * TRADING_DAYS_PER_YEAR)
    if value == 0:
        raise ValueError("股價完全沒有變動，無法估計波動度")
    # 用各段實際的離散程度算標準誤，不假設常態；股價常有極端報酬，常態公式會低估
    daily_variance = value * value / TRADING_DAYS_PER_YEAR
    scatter = math.sqrt(sum((sq - daily_variance * days) ** 2 for sq, days in zip(squares, spans, strict=True)))
    error = value * scatter / sum(spans) / daily_variance / 2
    return VolatilityEstimate(value, error, len(spans))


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
