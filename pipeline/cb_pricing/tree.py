"""納入信用風險的三元樹，採 Tsiveriotis–Fernandes（1998）的債券／股權拆分。

和二元樹解的是同一個模型。改用三元樹是因為股價間距可以自由選，能讓贖回門檻剛好落在
節點上，也能讓賣回日、付息日剛好落在時間點上。
"""

from __future__ import annotations

import math

import numpy as np

from .contracts import TRADING_DAYS_PER_YEAR, Bond, Market, Valuation, validate

MIN_STEPS = 600
# 股價範圍：到期分布的標準差倍數
WIDTH = 6.0


def accrued(bond: Bond, t: float) -> float:
    if not bond.coupon or not bond.coupon_times:
        return 0.0
    upcoming = [x for x in bond.coupon_times if x > t + 1e-9]
    if not upcoming:
        return 0.0
    return bond.coupon * max(0.0, 1 - (min(upcoming) - t) / bond.coupon_period)


def time_grid(bond: Bond, step: float) -> np.ndarray:
    """等距時間點，加上所有契約日期。"""
    dates = [0.0, bond.maturity, *(p.time for p in bond.puts), *bond.coupon_times, bond.conversion_start]
    if bond.conversion_end is not None:
        dates.append(bond.conversion_end)
    if bond.call:
        dates += [bond.call.start, bond.call.end]
    regular = step * np.arange(math.ceil(bond.maturity / step - 1e-9))
    times = np.unique([*regular, *(d for d in dates if 0 <= d <= bond.maturity)])
    keep = np.concatenate([[True], np.diff(times) > 1e-9])
    return times[keep]


def smooth_payoff(x: np.ndarray, h: float, strike: float) -> tuple[np.ndarray, np.ndarray]:
    """max(strike, e^x) 的債券與股權部分，各取每個節點所屬區間的平均，避免跳動點造成誤差。"""
    low, high = x - h / 2, x + h / 2
    edge = np.clip(math.log(strike), low, high)
    return strike * (edge - low) / h, (np.exp(high) - np.exp(edge)) / h


def price_bond(bond: Bond, market: Market, *, refine: int = 1) -> Valuation:
    validate(bond, market)
    r, vol, call = market.risk_free_rate, market.volatility, bond.call
    drift = r - market.dividend_yield - vol * vol / 2
    cv0 = bond.conversion_ratio * market.stock_price
    days = bond.maturity * TRADING_DAYS_PER_YEAR
    step = 1 / TRADING_DAYS_PER_YEAR / math.ceil(MIN_STEPS / days) / refine
    times = time_grid(bond, step)
    n = len(times) - 1

    # 節點是 ln(轉換價值)；有贖回門檻時對齊門檻，否則對齊目前股價
    h = vol * math.sqrt(3 * step)
    barrier = call.trigger_ratio * bond.face if call and call.trigger_ratio is not None else None
    x0 = math.log(cv0)
    # 要連續多日達標時，每天只看一次收盤價，門檻放在兩個節點中間最準
    counting = call is not None and barrier is not None and call.consecutive_days > 1
    anchor = (math.log(barrier) + (h / 2 if counting else 0.0)) if barrier else x0
    reach = WIDTH * vol * math.sqrt(bond.maturity) + abs(drift) * bond.maturity + 3 * h
    x = anchor + h * np.arange(math.floor((x0 - reach - anchor) / h), math.ceil((x0 + reach - anchor) / h) + 1)
    cv = np.exp(x)
    above = cv >= barrier * (1 - 1e-12) if barrier else np.ones(len(x), bool)

    put_prices = {p.time: p.price for p in bond.puts}
    coupon_dates = [t for t in bond.coupon_times] if bond.coupon else []
    conversion_end = bond.maturity if bond.conversion_end is None else bond.conversion_end

    def on(dates, t):
        return next((d for d in dates if abs(d - t) < 1e-9), None)

    def exercise(t, cv, callable_now, debt, equity):
        """依序處理贖回、賣回、轉換。"""
        convertible = bond.conversion_start - 1e-9 <= t <= conversion_end + 1e-9
        interest = accrued(bond, t)
        if call and call.start - 1e-9 <= t <= call.end + 1e-9:
            limit = np.maximum(call.price + interest, cv if convertible else 0.0)
            called = callable_now & (debt + equity > limit)
            debt, equity = np.where(called, 0.0, debt), np.where(called, limit, equity)
        put = on(put_prices, t)
        if put is not None:
            floor = put_prices[put] + interest
            exercised = debt + equity < floor
            debt, equity = np.where(exercised, floor, debt), np.where(exercised, 0.0, equity)
        if convertible:
            converted = debt + equity < cv
            debt, equity = np.where(converted, 0.0, debt), np.where(converted, cv, equity)
        return debt, equity

    # 到期時轉換就領不到最後一期票息
    final = bond.redemption + (bond.coupon if on(coupon_dates, bond.maturity) is not None else 0.0)
    if conversion_end >= bond.maturity - 1e-9:
        debt, equity = smooth_payoff(x, h, final)
    else:
        debt, equity = np.full(len(x), final), np.zeros(len(x))

    # 連續天數：第 c 列是「到前一天為止已連續 c 天達標」的價值，最後一列代表已達天數
    if counting:
        states = call.consecutive_days + 1
        debt, equity = np.tile(debt, (states, 1)), np.tile(equity, (states, 1))
        above = np.zeros_like(debt, bool)
        above[-1] = True
        met = cv >= barrier

    def observe_close(v):
        """收盤後更新天數：達標加 1，未達標歸零。"""
        out = np.tile(v[0], (len(v), 1))
        out[:-1, met] = v[1:, met]
        out[-1, met] = v[-1, met]
        return out

    for i in range(n - 1, -1, -1):
        dt = times[i + 1] - times[i]
        second, first = (vol * vol * dt + (drift * dt) ** 2) / h**2, drift * dt / h
        up, down = (second + first) / 2, (second - first) / 2

        def hold(v, edge_growth, discount, up=up, down=down):
            out = np.empty_like(v)
            out[..., 1:-1] = up * v[..., 2:] + (1 - up - down) * v[..., 1:-1] + down * v[..., :-2]
            out[..., 0], out[..., -1] = v[..., 0], v[..., -1] * edge_growth
            return out * discount

        risk_free = math.exp(-r * dt)
        debt = hold(debt, 1.0, risk_free * math.exp(-market.credit_spread * dt))
        equity = hold(equity, math.exp((r - market.dividend_yield) * dt), risk_free)
        if i:
            debt, equity = exercise(times[i], cv, above, debt, equity)
            if on(coupon_dates, times[i]) is not None:
                debt = debt + bond.coupon
            if counting:
                day = times[i] * TRADING_DAYS_PER_YEAR
                if abs(day - round(day)) < 1e-6:
                    if call.start - 1e-9 <= times[i] <= call.end + 1e-9:
                        debt, equity = observe_close(debt), observe_close(equity)
                    else:
                        debt, equity = np.tile(debt[0], (states, 1)), np.tile(equity[0], (states, 1))
    if counting:
        debt, equity = debt[call.days_met], equity[call.days_met]

    # 評價日：先在節點間內插出目前股價的續抱價值，再檢查能否立即贖回、賣回、轉換
    k = min(max(int((x0 - x[0]) / h + 1e-9) - 1, 0), len(x) - 4)
    u = (x0 - x[k]) / h
    weights, slopes = lagrange(u)
    held = np.array([weights @ debt[k : k + 4]]), np.array([weights @ equity[k : k + 4]])
    slope = float(slopes @ (debt + equity)[k : k + 4]) / h / cv0
    if counting:
        triggered = np.array([call.days_met == call.consecutive_days])
    else:
        triggered = np.array([barrier is None or cv0 >= barrier])
    now_debt, now_equity = (float(v[0]) for v in exercise(0.0, np.array([cv0]), triggered, *held))
    if now_debt == held[0][0] and now_equity == held[1][0]:
        delta = slope
    else:
        delta = 1.0 if now_equity == cv0 else 0.0
    return Valuation(now_debt + now_equity, now_debt, now_equity, delta)


def lagrange(u: float) -> tuple[np.ndarray, np.ndarray]:
    """節點 0、1、2、3 的三次內插權重與一階導數權重。"""
    weights, slopes = np.empty(4), np.empty(4)
    for j in range(4):
        others = [m for m in range(4) if m != j]
        scale = math.prod(j - m for m in others)
        weights[j] = math.prod(u - m for m in others) / scale
        slopes[j] = sum(math.prod(u - m for m in others if m != skip) for skip in others) / scale
    return weights, slopes
