"""納入信用風險的三元樹，採 Tsiveriotis–Fernandes（1998）的債券／股權拆分。

和二元樹解的是同一個模型。改用三元樹是因為股價間距可以自由選，能讓贖回門檻剛好落在
節點上，也能讓賣回日、付息日剛好落在時間點上。
"""

from __future__ import annotations

import itertools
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


def time_grid(bond: Bond, step: float, counting: bool) -> np.ndarray:
    """契約日期（要計算連續天數時再加上每日收盤）之間各自等分，每步不超過 step。"""
    dates = {0.0, bond.maturity, bond.conversion_start, *(p.time for p in bond.puts), *bond.coupon_times}
    if bond.conversion_end is not None:
        dates.add(bond.conversion_end)
    if bond.call:
        dates |= {bond.call.start, bond.call.end}
        if counting:
            closes = math.floor(bond.call.end * TRADING_DAYS_PER_YEAR + 1e-6)
            dates |= {k / TRADING_DAYS_PER_YEAR for k in range(1, closes + 1)}
    knots = [0.0]
    for date in sorted(d for d in dates if 0 < d <= bond.maturity):
        if date - knots[-1] > 1e-9:
            knots.append(date)
    pieces = [
        np.linspace(left, right, math.ceil((right - left) / step - 1e-6), endpoint=False)
        for left, right in itertools.pairwise(knots)
    ]
    return np.concatenate([*pieces, knots[-1:]])


def smooth_payoff(x: np.ndarray, h: float, strike: float) -> tuple[np.ndarray, np.ndarray]:
    """max(strike, e^x) 的債券與股權部分，各取每個節點所屬區間的平均，避免跳動點造成誤差。"""
    low, high = x - h / 2, x + h / 2
    edge = np.clip(math.log(strike), low, high)
    return strike * (edge - low) / h, (np.exp(high) - np.exp(edge)) / h


def exercised_share(gain: np.ndarray) -> np.ndarray:
    """每個節點所屬區間中，賣回比續抱有利（gain > 0）的比例。

    賣回時股權部分整個轉為債券部分，分界點落在兩節點之間時若只取 0 或 1，價格會隨格點跳動。
    """
    share = (gain > 0).astype(float)
    left, right = gain[..., :-1], gain[..., 1:]
    crossing = np.nonzero((left > 0) & (right <= 0))
    # 分界點與左節點的距離，以節點間距為單位
    position = left[crossing] / (left[crossing] - right[crossing])
    before, after = crossing, (*crossing[:-1], crossing[-1] + 1)
    share[before] = np.minimum(1.0, 0.5 + position)
    share[after] = np.maximum(0.0, position - 0.5)
    return share


def price_bond(bond: Bond, market: Market, *, refine: int = 1) -> Valuation:
    """計算理論價。refine 是時間與股價格點加密的倍數，只用來檢查收斂。"""
    validate(bond, market)
    call = bond.call
    days = bond.maturity * TRADING_DAYS_PER_YEAR
    if call is None or call.trigger_ratio is None or call.consecutive_days == 1:
        return solve(bond, market, math.ceil(MIN_STEPS / days) * refine, counting=False)
    # 追蹤連續天數時，誤差與步數成反比；用疏、密兩次結果外插，比直接加密準也比較快
    steps_per_day = math.ceil(MIN_STEPS / 2 / days) * refine
    coarse, fine = (solve(bond, market, steps_per_day * k, counting=True) for k in (1, 2))
    debt, equity, delta = (2 * getattr(fine, f) - getattr(coarse, f) for f in ("debt", "equity", "delta"))
    conversion_value = bond.conversion_ratio * market.stock_price
    if fine.price == conversion_value:
        return fine
    return Valuation(debt + equity, debt, equity, delta)


def solve(bond: Bond, market: Market, steps_per_day: int, *, counting: bool) -> Valuation:
    r, vol, call = market.risk_free_rate, market.volatility, bond.call
    drift = r - market.dividend_yield - vol * vol / 2
    cv0 = bond.conversion_ratio * market.stock_price
    step = 1 / TRADING_DAYS_PER_YEAR / steps_per_day
    times = time_grid(bond, step, counting)
    n = len(times) - 1

    # 節點是 ln(轉換價值)；有贖回門檻時對齊門檻，否則對齊目前股價
    h = vol * math.sqrt(3 * step)
    barrier = call.trigger_ratio * bond.face if call and call.trigger_ratio is not None else None
    x0 = math.log(cv0)
    # 要連續多日達標時，每天只看一次收盤價，門檻放在兩個節點中間最準
    anchor = (math.log(barrier) + (h / 2 if counting else 0.0)) if barrier else x0
    reach = WIDTH * vol * math.sqrt(bond.maturity) + abs(drift) * bond.maturity + 3 * h
    top = x0 + reach
    if barrier:
        # 股價遠高於門檻時必定很快被贖回，價值就是轉換價值，更高的節點不必計算
        until_called = call.consecutive_days / TRADING_DAYS_PER_YEAR + call.start + bond.maturity - call.end
        margin = WIDTH * vol * math.sqrt(max(until_called, 0.0)) + 3 * h
        top = min(top, max(x0, math.log(barrier)) + margin)
    x = anchor + h * np.arange(math.floor((x0 - reach - anchor) / h), math.ceil((top - anchor) / h) + 1)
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
        if callable_now is not None and call and call.start - 1e-9 <= t <= call.end + 1e-9:
            limit = np.maximum(call.price + interest, cv if convertible else 0.0)
            called = callable_now & (debt + equity > limit)
            if called.any():
                debt, equity = np.where(called, 0.0, debt), np.where(called, limit, equity)
        put = on(put_prices, t)
        if put is not None:
            floor = put_prices[put] + interest
            share = exercised_share(floor - debt - equity)
            debt, equity = share * floor + (1 - share) * debt, (1 - share) * equity
        if convertible:
            converted = debt + equity < cv
            if converted.any():
                debt, equity = np.where(converted, 0.0, debt), np.where(converted, cv, equity)
        return debt, equity

    # 到期時轉換就領不到最後一期票息
    final = bond.redemption + (bond.coupon if on(coupon_dates, bond.maturity) is not None else 0.0)
    if conversion_end >= bond.maturity - 1e-9:
        debt, equity = smooth_payoff(x, h, final)
    else:
        debt, equity = np.full(len(x), final), np.zeros(len(x))

    # 每一塊是 (節點範圍, 可否贖回, 債券部分, 股權部分)。
    # 第一塊是一般狀態。要連續達標時，另有一塊存「已連續 1、2、…天達標」的各列：
    # 這些狀態昨天收盤時高於門檻，所以只需要門檻附近以上的節點。
    if counting:
        first_met = int(np.searchsorted(x, math.log(barrier)))
        start = max(first_met - steps_per_day - 8, 0)
        near = slice(start, None)
        due = np.zeros((call.consecutive_days, len(x) - start), bool)
        due[-1] = True
        shape = (call.consecutive_days, 1)
        blocks = [
            (slice(None), None, debt, equity),
            (near, due, np.tile(debt[near], shape), np.tile(equity[near], shape)),
        ]
    else:
        blocks = [(slice(None), cv >= barrier * (1 - 1e-12) if barrier else np.ones(len(x), bool), debt, equity)]

    def observe_close(plain, runs):
        """收盤後更新天數：達標加 1（已滿則不變），未達標歸零。"""
        met = slice(first_met - start, None)
        after = np.tile(plain[near], (len(runs), 1))
        after[:-1, met] = runs[1:, met]
        after[-1, met] = runs[-1, met]
        before = plain.copy()
        before[first_met:] = runs[0, met]
        return before, after

    for i in range(n - 1, -1, -1):
        dt = times[i + 1] - times[i]
        variance = vol * vol * dt
        if i == n - 1:
            # 到期損益取區間平均，等於多了 h²/12 的變異數，在最後一步扣回
            variance = max(variance - h * h / 12, 0.0)
        second, first = (variance + (drift * dt) ** 2) / h**2, drift * dt / h
        up, down = (second + first) / 2, (second - first) / 2
        risk_free = math.exp(-r * dt)
        risky = risk_free * math.exp(-market.credit_spread * dt)
        growth = math.exp((r - market.dividend_yield) * dt)

        def hold(v, discount, edge_growth, up=up, down=down):
            out = np.empty_like(v)
            out[..., 1:-1] = (1 - up - down) * discount * v[..., 1:-1]
            out[..., 1:-1] += up * discount * v[..., 2:]
            out[..., 1:-1] += down * discount * v[..., :-2]
            out[..., 0], out[..., -1] = v[..., 0] * discount, v[..., -1] * edge_growth * discount
            return out

        coupon = bond.coupon if on(coupon_dates, times[i]) is not None else 0.0
        updated = []
        for nodes, callable_now, block_debt, block_equity in blocks:
            block_debt, block_equity = hold(block_debt, risky, 1.0), hold(block_equity, risk_free, growth)
            if i:
                block_debt, block_equity = exercise(times[i], cv[nodes], callable_now, block_debt, block_equity)
                block_debt = block_debt + coupon
            updated.append((nodes, callable_now, block_debt, block_equity))
        blocks = updated

        day = times[i] * TRADING_DAYS_PER_YEAR
        if counting and i and abs(day - round(day)) < 1e-6:
            (all_nodes, never, debt, equity), (_, _, debt_runs, equity_runs) = blocks
            if call.start - 1e-9 <= times[i] <= call.end + 1e-9:
                (debt, debt_runs), (equity, equity_runs) = observe_close(debt, debt_runs), observe_close(equity, equity_runs)
            else:
                debt_runs, equity_runs = np.tile(debt[near], shape), np.tile(equity[near], shape)
            blocks = [(all_nodes, never, debt, equity), (near, due, debt_runs, equity_runs)]

    _, _, debt, equity = blocks[0]
    if counting and call.days_met:
        # 已連續達標表示今天收盤高於門檻，目前股價一定在這一塊的範圍內
        _, _, debt_runs, equity_runs = blocks[1]
        debt, equity, x = debt_runs[call.days_met - 1], equity_runs[call.days_met - 1], x[near]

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
