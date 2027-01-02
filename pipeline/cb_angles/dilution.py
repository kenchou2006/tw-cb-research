"""轉換後的股本稀釋：會多出多少股，和對理論價最多影響多少。

Schulz–Trautmann（1994）與 Sidenius（1996）指出，用觀察到的股價與股價波動度評價時，
稀釋大致已反映在股價裡，不必再調整。所以這裡算的是「股價完全沒有反映」時的極端情況，不是要改掉理論價。
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from statistics import NormalDist

import numpy as np

from cb_pricing import Bond, Market, price_bond

_cdf = NormalDist().cdf
TREE_STEPS = 1200


def new_shares(bonds: Iterable[tuple[float, float]]) -> float:
    """全部轉換時增加的股數。bonds 是同一家公司每檔可轉債的（流通在外面額, 目前轉換價）。"""
    return sum(outstanding / conversion_price for outstanding, conversion_price in bonds)


def shares_kept(shares_outstanding: float, added: float) -> float:
    """轉換後，原有股數占全部股數的比例。1 減去這個數字就是原股東被稀釋的比例。"""
    if shares_outstanding <= 0 or added < 0:
        raise ValueError("已發行股數必須大於 0，新增股數不可為負")
    return shares_outstanding / (shares_outstanding + added)


def price_if_unanticipated(bond: Bond, market: Market, kept: float) -> float:
    """假設股價完全沒有反映稀釋時的理論價。真實情況介於它和原本的理論價之間。"""
    return price_bond(bond, market).price + dilution_effect(bond, market, kept)


def dilution_effect(bond: Bond, market: Market, kept: float) -> float:
    """股價完全沒有反映稀釋時，理論價會少多少（負數）。

    轉換時公司少了 100 元負債、多了新股，
    每股價值變成（原市值 + 省下的負債）÷ 新的股數，所以轉換價值由 C 變成 100 ×（1 − kept）+ kept × C。
    兩次都用同一棵樹計算再相減，格點誤差大多互相抵銷。
    """
    if not 0 < kept <= 1:
        raise ValueError("原有股數的比例必須大於 0、不超過 1")
    if bond.coupon:
        raise ValueError("尚不支援有票息的債券")
    return tree_price(bond, market, kept) - tree_price(bond, market, 1.0)


def tree_price(bond: Bond, market: Market, kept: float) -> float:
    """Tsiveriotis–Fernandes 二元樹，轉換價值可以打折。贖回門檻採一碰到就生效，所以只用來算差額，不當成理論價。"""
    dt = bond.maturity / TREE_STEPS
    up = math.exp(market.volatility * math.sqrt(dt))
    growth, discount = math.exp((market.risk_free_rate - market.dividend_yield) * dt), math.exp(-market.risk_free_rate * dt)
    rise = (growth - 1 / up) / (up - 1 / up)
    call, puts = bond.call, {round(p.time / dt): p.price for p in bond.puts}
    conversion_end = bond.maturity if bond.conversion_end is None else bond.conversion_end

    def exercise(i, debt, equity):
        """依序處理贖回、賣回、轉換，順序和主要模型相同。"""
        conversion = bond.conversion_ratio * market.stock_price * up ** np.arange(-i, i + 1, 2.0)
        convertible = bond.conversion_start - dt / 2 <= i * dt <= conversion_end + dt / 2
        worth = bond.face * (1 - kept) + kept * conversion if convertible else np.zeros(i + 1)
        if call and i < TREE_STEPS and call.start - dt / 2 <= i * dt <= call.end + dt / 2:
            limit = np.maximum(call.price, worth)
            allowed = call.trigger_ratio is None or conversion >= call.trigger_ratio * bond.face
            called = allowed & (debt + equity > limit)
            debt, equity = np.where(called, 0.0, debt), np.where(called, limit, equity)
        if i in puts:
            put = debt + equity < puts[i]
            debt, equity = np.where(put, puts[i], debt), np.where(put, 0.0, equity)
        converted = debt + equity < worth
        return np.where(converted, 0.0, debt), np.where(converted, worth, equity)

    debt, equity = exercise(TREE_STEPS, np.full(TREE_STEPS + 1, bond.redemption), np.zeros(TREE_STEPS + 1))
    for i in range(TREE_STEPS - 1, -1, -1):
        debt = (rise * debt[1:] + (1 - rise) * debt[:-1]) * discount * math.exp(-market.credit_spread * dt)
        equity = (rise * equity[1:] + (1 - rise) * equity[:-1]) * discount
        debt, equity = exercise(i, debt, equity)
    return float(debt[0] + equity[0])


def call_option(asset: float, strike: float, volatility: float, rate: float, years: float) -> tuple[float, float]:
    """Black–Scholes 買權價值與 N(d1)。"""
    spread = volatility * math.sqrt(years)
    d1 = math.log(asset / strike) / spread + rate * years / spread + spread / 2
    return asset * _cdf(d1) - strike * math.exp(-rate * years) * _cdf(d1 - spread), _cdf(d1)


def diluted_warrant(asset: float, strike: float, volatility: float, rate: float, years: float, *, ratio: float) -> float:
    """教科書的稀釋公式。asset 是每股的公司權益價值（含認股權證），ratio 是新股數 ÷ 原股數。"""
    return call_option(asset, strike, volatility, rate, years)[0] / (1 + ratio)


def warrant_from_stock(stock: float, strike: float, volatility: float, rate: float, years: float, *, ratio: float) -> float:
    """只知道股價與股價波動度時，先反推公司價值與其波動度，再套用稀釋公式。

    結果和不考慮稀釋、直接用股價計算的買權幾乎相同，用來確認理論價不必另外扣除稀釋。
    """

    def asset_for(asset_volatility: float) -> float:
        # 股價 = 每股公司價值 − ratio × 權證價值
        low, high = stock, stock * (1 + ratio)
        for _ in range(60):
            middle = (low + high) / 2
            if middle - ratio * diluted_warrant(middle, strike, asset_volatility, rate, years, ratio=ratio) < stock:
                low = middle
            else:
                high = middle
        return (low + high) / 2

    # 公司價值的波動度不低於股價波動度，也不會超過它的 1 + ratio 倍
    low, high = volatility, volatility * (1 + ratio)
    for _ in range(60):
        middle = (low + high) / 2
        asset = asset_for(middle)
        slope = 1 - ratio / (1 + ratio) * call_option(asset, strike, middle, rate, years)[1]
        if middle * asset / stock * slope < volatility:
            low = middle
        else:
            high = middle
    return diluted_warrant(asset, strike, middle, rate, years, ratio=ratio)
