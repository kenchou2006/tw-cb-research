"""納入信用風險的 CRR 二元樹，採 Tsiveriotis–Fernandes（1998）的債券／股權拆分。"""

from __future__ import annotations

import math

import numpy as np

from .contracts import Bond, Market, Valuation, validate

STEPS = 500


def accrued(bond: Bond, t: float) -> float:
    if not bond.coupon or not bond.coupon_times:
        return 0.0
    upcoming = [x for x in bond.coupon_times if x > t + 1e-9]
    if not upcoming:
        return 0.0
    return bond.coupon * max(0.0, 1 - (min(upcoming) - t) / bond.coupon_period)


def price_bond(bond: Bond, market: Market, *, refine: int = 1) -> Valuation:
    validate(bond, market)
    n = STEPS * refine
    dt = bond.maturity / n
    r, vol = market.risk_free_rate, market.volatility
    up = math.exp(vol * math.sqrt(dt))
    p = (math.exp((r - market.dividend_yield) * dt) - 1 / up) / (up - 1 / up)
    if not 0 < p < 1:
        raise ValueError("步數不足，無法建立無套利的二元樹")
    risk_free, risky = math.exp(-r * dt), math.exp(-(r + market.credit_spread) * dt)
    cv0 = bond.conversion_ratio * market.stock_price
    puts = {round(x.time / dt): x.price for x in bond.puts}
    coupons = {round(t / dt) for t in bond.coupon_times} if bond.coupon else set()
    # 到期時轉換就領不到最後一期票息
    final_coupon = bond.coupon if n in coupons else 0.0
    conversion_end = bond.maturity if bond.conversion_end is None else bond.conversion_end

    debt = equity = np.zeros(0)
    layers = {}
    for i in range(n, -1, -1):
        t = i * dt
        cv = cv0 * up ** (2.0 * np.arange(i + 1) - i)
        convertible = bond.conversion_start - 1e-9 <= t <= conversion_end + 1e-9
        if i == n:
            debt, equity = np.full(i + 1, bond.redemption + final_coupon), np.zeros(i + 1)
        else:
            debt = risky * (p * debt[1:] + (1 - p) * debt[:-1])
            equity = risk_free * (p * equity[1:] + (1 - p) * equity[:-1])
        interest = accrued(bond, t)
        call = bond.call
        if call and call.start <= t <= call.end:
            limit = np.maximum(call.price + interest, cv if convertible else 0.0)
            called = debt + equity > limit
            if call.trigger_ratio is not None:
                called &= cv >= call.trigger_ratio * bond.face
            debt, equity = np.where(called, 0.0, debt), np.where(called, limit, equity)
        if i in puts:
            exercised = debt + equity < puts[i] + interest
            debt = np.where(exercised, puts[i] + interest, debt)
            equity = np.where(exercised, 0.0, equity)
        if convertible:
            converted = debt + equity < cv
            debt, equity = np.where(converted, 0.0, debt), np.where(converted, cv, equity)
        if i in coupons and i < n:
            debt = debt + bond.coupon
        if i <= 1:
            layers[i] = (cv, debt + equity)
    cv, value = layers[1]
    delta = (value[1] - value[0]) / (cv[1] - cv[0])
    return Valuation(float(debt[0] + equity[0]), float(debt[0]), float(equity[0]), float(delta))
