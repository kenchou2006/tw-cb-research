"""納入信用風險的三元樹。

預設採 Tsiveriotis–Fernandes（1998）的債券／股權拆分，也可改用 Ayache–Forsyth–Vetzal（2003）
的違約模型作對照。

和二元樹解的是同一個模型。改用三元樹是因為股價間距可以自由選，能讓贖回門檻剛好落在
節點上，也能讓賣回日、付息日剛好落在時間點上。
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Sequence
from dataclasses import replace

import numpy as np

from .contracts import TRADING_DAYS_PER_YEAR, Bond, DefaultModel, Market, Valuation, validate

MIN_STEPS = 600
# 股價範圍：到期分布的標準差倍數
WIDTH = 5.0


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


def price_bond(bond: Bond, market: Market, *, model: DefaultModel | None = None, refine: int = 1) -> Valuation:
    """計算理論價。

    model 為 None 時用 TF 模型。refine 是時間與股價格點加密的倍數，只用來檢查收斂。
    """
    return price_curve(bond, market, [market.stock_price], model=model, refine=refine)[0]


def price_curve(
    bond: Bond,
    market: Market,
    stock_prices: Sequence[float],
    *,
    model: DefaultModel | None = None,
    refine: int = 1,
) -> list[Valuation]:
    """一次算出多個目前股價的理論價，只需要解一次。

    股價低於贖回門檻時，已連續達標天數視為 0。
    """
    for stock in stock_prices:
        call = bond.call
        if call and call.trigger_ratio is not None and stock < call.trigger_ratio * bond.conversion_price * (1 - 1e-9):
            if stock != market.stock_price:
                call = replace(call, days_met=0)
        validate(replace(bond, call=call), replace(market, stock_price=stock))
    call = bond.call
    days = bond.maturity * TRADING_DAYS_PER_YEAR
    if call is None or call.trigger_ratio is None or call.consecutive_days == 1:
        return solve(bond, market, stock_prices, math.ceil(MIN_STEPS / days) * refine, model, counting=False)
    # 追蹤連續天數時，誤差與步數成反比；用疏、密兩次結果外插，比直接加密準也比較快
    steps_per_day = math.ceil(MIN_STEPS / 2 / days) * refine
    coarse, fine = (solve(bond, market, stock_prices, steps_per_day * k, model, counting=True) for k in (1, 2))
    return [
        extrapolate(low, high, bond.conversion_ratio * stock)
        for low, high, stock in zip(coarse, fine, stock_prices, strict=True)
    ]


def extrapolate(coarse: Valuation, fine: Valuation, conversion_value: float) -> Valuation:
    if fine.price == conversion_value:
        return fine
    debt, equity, delta = (2 * getattr(fine, f) - getattr(coarse, f) for f in ("debt", "equity", "delta"))
    return Valuation(debt + equity, debt, equity, delta)


def solve(
    bond: Bond,
    market: Market,
    stock_prices: Sequence[float],
    steps_per_day: int,
    model: DefaultModel | None,
    *,
    counting: bool,
) -> list[Valuation]:
    r, vol, call = market.risk_free_rate, market.volatility, bond.call
    if model:
        # 存活期間股價多漲一點，補償違約時的下跌；兩部分都以無風險利率加違約強度折現
        hazard = market.credit_spread / (1 - model.recovery)
        carry = r + hazard * model.stock_drop - market.dividend_yield
        debt_rate = equity_rate = r + hazard
    else:
        hazard, carry = 0.0, r - market.dividend_yield
        debt_rate, equity_rate = r + market.credit_spread, r
    drift = carry - vol * vol / 2
    lowest, highest = (math.log(bond.conversion_ratio * f(stock_prices)) for f in (min, max))
    step = 1 / TRADING_DAYS_PER_YEAR / steps_per_day
    times = time_grid(bond, step, counting)
    n = len(times) - 1

    # 節點是 ln(轉換價值)；有贖回門檻時對齊門檻，否則對齊目前股價
    h = vol * math.sqrt(3 * step)
    barrier = call.trigger_ratio * bond.face if call and call.trigger_ratio is not None else None
    # 要連續多日達標時，每天只看一次收盤價，門檻放在兩個節點中間最準
    anchor = (math.log(barrier) + (h / 2 if counting else 0.0)) if barrier else math.log(bond.conversion_ratio * market.stock_price)
    reach = WIDTH * vol * math.sqrt(bond.maturity) + abs(drift) * bond.maturity + 3 * h
    top = highest + reach
    if barrier:
        # 股價遠高於門檻時必定很快被贖回，價值就是轉換價值，更高的節點不必計算
        until_called = call.consecutive_days / TRADING_DAYS_PER_YEAR + call.start + bond.maturity - call.end
        margin = WIDTH * vol * math.sqrt(max(until_called, 0.0)) + 3 * h
        top = min(top, max(highest, math.log(barrier)) + margin)
    x = anchor + h * np.arange(math.floor((lowest - reach - anchor) / h), math.ceil((top - anchor) / h) + 1)
    cv = np.exp(x)

    put_prices = {p.time: p.price for p in bond.puts}
    coupon_dates = [t for t in bond.coupon_times] if bond.coupon else []
    conversion_end = bond.maturity if bond.conversion_end is None else bond.conversion_end

    def on(dates, t):
        return next((d for d in dates if abs(d - t) < 1e-9), None)

    def exercise(t, cv, callable_now, debt, equity):
        """依序處理贖回、賣回、轉換，直接改寫傳入的陣列。"""
        convertible = bond.conversion_start - 1e-9 <= t <= conversion_end + 1e-9
        interest = accrued(bond, t)
        if callable_now is not None and call and call.start - 1e-9 <= t <= call.end + 1e-9:
            limit = np.maximum(call.price + interest, cv if convertible else np.zeros_like(cv))
            # 要連續達標時只有最後一列可贖回
            row = -1 if counting and debt.ndim == 2 else slice(None)
            called = callable_now & (debt[row] + equity[row] > limit)
            debt[row][called] = 0.0
            equity[row][called] = limit[called]
        put = on(put_prices, t)
        if put is not None:
            floor = put_prices[put] + interest
            share = exercised_share(floor - debt - equity)
            debt, equity = share * floor + (1 - share) * debt, (1 - share) * equity
        if convertible:
            converted = debt + equity < cv
            if converted.any():
                debt[converted] = 0.0
                np.copyto(equity, cv, where=converted)
        return debt, equity

    # 到期時轉換就領不到最後一期票息
    final = bond.redemption + (bond.coupon if on(coupon_dates, bond.maturity) is not None else 0.0)
    if conversion_end >= bond.maturity - 1e-9:
        debt, equity = smooth_payoff(x, h, final)
    else:
        debt, equity = np.full(len(x), final), np.zeros(len(x))

    if hazard:
        default_value = np.maximum(cv * (1 - model.stock_drop), model.recovery * bond.face)

    # 每一塊是 (節點範圍, 可否贖回, 債券部分, 股權部分)。
    # 第一塊是一般狀態。要連續達標時，另有一塊存「已連續 1、2、…天達標」的各列：
    # 這些狀態昨天收盤時高於門檻，所以只需要門檻附近以上的節點。
    if counting:
        first_met = int(np.searchsorted(x, math.log(barrier)))
        start = max(first_met - steps_per_day - 8, 0)
        near = slice(start, None)
        due = np.ones(len(x) - start, bool)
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
        debt_discount, equity_discount = math.exp(-debt_rate * dt), math.exp(-equity_rate * dt)
        growth = math.exp(carry * dt)

        def hold(v, discount, edge_growth, up=up, down=down):
            out = np.empty_like(v)
            inner, scratch = out[..., 1:-1], np.empty_like(v[..., 1:-1])
            np.multiply(v[..., 1:-1], (1 - up - down) * discount, out=inner)
            inner += np.multiply(v[..., 2:], up * discount, out=scratch)
            inner += np.multiply(v[..., :-2], down * discount, out=scratch)
            out[..., 0], out[..., -1] = v[..., 0] * discount, v[..., -1] * edge_growth * discount
            return out

        if hazard:
            # 這一步內違約所得的現值，取頭尾平均
            on_default = hazard * dt / 2 * (default_value + hold(default_value, equity_discount, growth))
        coupon = bond.coupon if on(coupon_dates, times[i]) is not None else 0.0
        updated = []
        for nodes, callable_now, block_debt, block_equity in blocks:
            block_debt, block_equity = hold(block_debt, debt_discount, 1.0), hold(block_equity, equity_discount, growth)
            if hazard:
                block_equity += on_default[nodes]
            if i:
                block_debt, block_equity = exercise(times[i], cv[nodes], callable_now, block_debt, block_equity)
                block_debt = block_debt + coupon
            updated.append((nodes, callable_now, block_debt, block_equity))
        blocks = updated

        day = times[i] * TRADING_DAYS_PER_YEAR
        if counting and i and abs(day - round(day)) < 1e-6:
            (all_nodes, never, debt, equity), (_, _, debt_runs, equity_runs) = blocks
            if call.start - 1e-9 <= times[i] <= call.end + 1e-9:
                (debt, debt_runs), (equity, equity_runs) = (
                    observe_close(debt, debt_runs),
                    observe_close(equity, equity_runs),
                )
            else:
                debt_runs, equity_runs = np.tile(debt[near], shape), np.tile(equity[near], shape)
            blocks = [(all_nodes, never, debt, equity), (near, due, debt_runs, equity_runs)]

    def value_now(stock: float) -> Valuation:
        """在節點間內插出目前股價的續抱價值，再檢查能否立即贖回、賣回、轉換。"""
        cv0 = bond.conversion_ratio * stock
        nodes, _, debt, equity = blocks[0]
        days_met = call.days_met if counting and cv0 >= barrier * (1 - 1e-9) else 0
        if days_met:
            # 已連續達標表示今天收盤高於門檻，目前股價一定在這一塊的範圍內
            nodes, _, debt_runs, equity_runs = blocks[1]
            debt, equity = debt_runs[days_met - 1], equity_runs[days_met - 1]
        grid = x[nodes]
        position = (math.log(cv0) - grid[0]) / h
        k = min(max(int(position + 1e-9) - 1, 0), len(grid) - 4)
        weights, slopes = lagrange(position - k)
        held = np.array([weights @ debt[k : k + 4]]), np.array([weights @ equity[k : k + 4]])
        if counting:
            triggered = np.array([days_met == call.consecutive_days])
        else:
            triggered = np.array([barrier is None or cv0 >= barrier])
        now_debt, now_equity = (float(v[0]) for v in exercise(0.0, np.array([cv0]), triggered, *(v.copy() for v in held)))
        if now_debt == held[0][0] and now_equity == held[1][0]:
            delta = float(slopes @ (debt + equity)[k : k + 4]) / h / cv0
        else:
            delta = 1.0 if now_equity == cv0 else 0.0
        return Valuation(now_debt + now_equity, now_debt, now_equity, delta)

    return [value_now(stock) for stock in stock_prices]


def lagrange(u: float) -> tuple[np.ndarray, np.ndarray]:
    """節點 0、1、2、3 的三次內插權重與一階導數權重。"""
    weights, slopes = np.empty(4), np.empty(4)
    for j in range(4):
        others = [m for m in range(4) if m != j]
        scale = math.prod(j - m for m in others)
        weights[j] = math.prod(u - m for m in others) / scale
        slopes[j] = sum(math.prod(u - m for m in others if m != skip) for skip in others) / scale
    return weights, slopes
