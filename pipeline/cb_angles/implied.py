"""市場的預期：由市價反推隱含波動度與隱含信用利差。

這是輸出，不是輸入。把反推的數字放回理論價，理論價必定等於市價，要檢驗的偏誤就消失了。
市價只有一個，所以波動度與利差只能固定其中一個、反推另一個，不能同時求出。
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from cb_pricing import Bond, Market, price_bond

VOLATILITIES = (0.05, 0.1, 0.2, 0.35, 0.6, 1.0, 1.5)
SPREADS = (0.0, 0.01, 0.03, 0.07, 0.15, 0.3, 0.6)
# 理論價的計算誤差以 0.05 元為限。輸入差 1 個百分點、理論價變動還不到這個數字時，反推的結果沒有意義
PRICE_ERROR = 0.05
STEP = 0.01


@dataclass(frozen=True)
class Implied:
    """status 是 found 才有 value：

    price_too_low／price_too_high：範圍內任何數值算出的理論價都比市價高／低。
    several：不只一個解，都列在 candidates。
    insensitive：理論價幾乎不受這個輸入影響，任何答案都不可靠。
    """

    status: str
    value: float | None = None
    candidates: tuple[float, ...] = ()


def solve_input(price_of: Callable[[float], float], grid: Sequence[float], target: float) -> Implied:
    """在 grid 的範圍內找出讓 price_of(x) 等於 target 的 x。"""
    gaps = [price_of(x) - target for x in grid]
    if max(gaps) - min(gaps) < PRICE_ERROR and min(map(abs, gaps)) < PRICE_ERROR:
        return Implied("insensitive")
    roots = [x for x, gap in zip(grid, gaps, strict=True) if gap == 0]
    for (low, below), (high, above) in itertools.pairwise(zip(grid, gaps, strict=True)):
        if below * above < 0:
            roots.append(refine(lambda x: price_of(x) - target, low, high, below, above))
    if not roots:
        return Implied("price_too_low" if gaps[0] > 0 else "price_too_high")
    # 一段都等於市價時（例如理論價就是轉換價值），找到的只是那一段的端點
    reliable = [x for x in sorted(roots) if sensitivity(price_of, x, grid) >= PRICE_ERROR]
    if not reliable:
        return Implied("insensitive")
    if len(reliable) > 1:
        return Implied("several", candidates=tuple(reliable))
    return Implied("found", reliable[0], tuple(reliable))


def sensitivity(price_of: Callable[[float], float], x: float, grid: Sequence[float]) -> float:
    """x 變動 1 個百分點時，價格變動多少。"""
    low = max(grid[0], x - STEP / 2)
    high = min(grid[-1], low + STEP)
    return abs(price_of(high) - price_of(low)) * STEP / (high - low)


def refine(gap_of: Callable[[float], float], low: float, high: float, below: float, above: float) -> float:
    """Illinois 法：每次都保留變號的區間，一定會收斂，又比二分法少算很多次理論價。"""
    side = 0
    for _ in range(100):
        x = (low * above - high * below) / (above - below)
        gap = gap_of(x)
        if abs(gap) < PRICE_ERROR / 500 or high - low < 1e-7:
            break
        if gap * above > 0:
            high, above = x, gap
            below /= 2 if side == 1 else 1
            side = 1
        else:
            low, below = x, gap
            above /= 2 if side == -1 else 1
            side = -1
    return x


def implied_volatility(bond: Bond, market: Market, price: float) -> Implied:
    """市價隱含的股價波動度（5% 至 150%）。market.volatility 不會用到，信用利差用 market 的。"""
    return solve(bond, market, price, "volatility", VOLATILITIES)


def implied_credit_spread(bond: Bond, market: Market, price: float) -> Implied:
    """市價隱含的信用利差（0 至 60%）。market.credit_spread 不會用到，波動度用 market 的。"""
    return solve(bond, market, price, "credit_spread", SPREADS)


def solve(bond: Bond, market: Market, price: float, name: str, grid: Sequence[float]) -> Implied:
    if not price > 0:
        raise ValueError("市價必須大於 0；當天沒有成交時不要反推")
    return solve_input(lambda x: price_bond(bond, replace(market, **{name: x})).price, grid, price)
