"""評價輸入、對照模型與每日定價偏誤的檢驗標準。規則與 standards.py 相同：先訂標準再寫程式。

全部是模擬股價、虛構合約或文獻範例，不是真實行情。
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import replace
from datetime import date, timedelta

import numpy as np

from cb_pricing import TRADING_DAYS_PER_YEAR, Bond, Call, DefaultModel, Market, Put, price_bond, price_curve
from cb_pricing.daily import CallTerm, StockDay, Terms, deviation, value_day
from cb_pricing.estimates import historical_volatility, merton

from .standards import literature_case, synthetic_contracts

LIMITS = {
    # 波動度估計的平均相對偏差
    "volatility_bias": 0.01,
    # 估計值的離散程度 ÷ 理論下限 σ/√(2n)
    "volatility_efficiency": 1.1,
    # 自行回報的標準誤與實際離散程度的相對差距
    "volatility_stated_error": 0.1,
    # Merton 模型：文獻範例與反推誤差（相對值）
    "merton_literature": 0.001,
    "merton_round_trip": 1e-6,
    "merton_order_violations": 0,
    # Ayache–Forsyth–Vetzal 違約模型（元）
    "default_literature": 0.05,
    "default_closed_form": 0.02,
    "default_zero_hazard": 0.005,
    "default_convergence": 0.05,
    "default_violations": 0,
    # 一次算出多個股價的結果，與逐一計算的差距（元）
    "curve": 0.01,
    # 每日流程：日期與條款處理錯誤的件數
    "daily_mistakes": 0,
    # 模擬市場的定價偏誤，估計平均與真值的差距（百分點）
    "recovered_deviation": 0.5,
    # 45 種情境（5 種股價 × 3 種波動度 × 3 種利差）的秒數
    "scenario_seconds": 1.5,
}


# ---------------------------------------------------------------- 模擬股價


def tick(price: np.ndarray) -> np.ndarray:
    """證交所股票升降單位。"""
    return np.select([price < 10, price < 50, price < 100, price < 500, price < 1000], [0.01, 0.05, 0.1, 0.5, 1.0], 5.0)


def simulate_closes(rng, volatility, days, paths, *, start=60.0, missing=0.0, limited=True) -> np.ndarray:
    """回傳 (paths, days+1) 的收盤價，無成交為 nan。

    limited：收盤價受前一日收盤 ±10% 限制並取整到升降單位，未反映完的漲跌留到之後。
    """
    step = volatility / math.sqrt(TRADING_DAYS_PER_YEAR)
    latent = np.full(paths, start)
    shown = latent.copy()
    closes = [shown.copy()]
    for _ in range(days):
        latent = latent * np.exp(step * rng.standard_normal(paths) - step * step / 2)
        if limited:
            t = tick(shown)
            low, high = np.ceil(shown * 0.9 / t - 1e-9) * t, np.floor(shown * 1.1 / t + 1e-9) * t
            t = tick(latent)
            shown = np.clip(np.round(latent / t) * t, low, high)
        else:
            shown = latent.copy()
        closes.append(shown.copy())
    out = np.array(closes).T
    if missing:
        hidden = rng.random(out.shape) < missing
        hidden[:, [0, -1]] = False
        out[hidden] = np.nan
    return out


def volatility_checks(seed: int, volatilities) -> dict:
    rng = np.random.default_rng(seed)
    n, paths = 120, 4000
    biases, efficiency, stated = [], [], []
    for sigma in volatilities:
        for missing, limited in ((0.0, False), (0.3, False), (0.0, True), (0.2, True)):
            closes = simulate_closes(rng, sigma, n, paths, missing=missing, limited=limited)
            estimates = [historical_volatility([None if math.isnan(c) else c for c in row]) for row in closes]
            values = np.array([e.value for e in estimates])
            biases.append(abs(values.mean() / sigma - 1))
            if not missing and not limited:
                efficiency.append(values.std() / (sigma / math.sqrt(2 * n)))
            stated.append(abs(np.mean([e.standard_error for e in estimates]) / values.std() - 1))
    return {
        "volatility_bias": max(biases),
        "volatility_efficiency": max(efficiency),
        "volatility_stated_error": max(stated),
    }


# ---------------------------------------------------------------- Merton 模型


def merton_checks(seed: int) -> dict:
    # Hull 教科書範例：股權 3、股權波動度 80%、一年後到期負債 10、利率 5%
    hull = merton(equity=3.0, equity_volatility=0.8, debt=10.0, risk_free_rate=0.05, years=1.0)
    literature = max(
        abs(hull.asset_value / 12.40 - 1),
        abs(hull.asset_volatility / 0.2123 - 1),
        abs(hull.default_probability / 0.127 - 1),
    )
    rng, worst, mistakes = random.Random(seed), 0.0, 0
    from statistics import NormalDist

    cdf = NormalDist().cdf
    for _ in range(300):
        v, s, t, r = 100.0, rng.uniform(0.03, 0.8), rng.uniform(0.2, 5), rng.uniform(0.0, 0.03)
        debt = rng.uniform(1, 130)
        sd = s * math.sqrt(t)
        d1 = (math.log(v / debt) + r * t) / sd + sd / 2
        equity = v * cdf(d1) - debt * math.exp(-r * t) * cdf(d1 - sd)
        if equity < 1.0:
            continue
        result = merton(equity, cdf(d1) * v / equity * s, debt, r, t)
        worst = max(worst, abs(result.asset_value / v - 1), abs(result.asset_volatility / s - 1))
        base = merton(50, 0.4, debt, r, t)
        mistakes += merton(50, 0.45, debt, r, t).credit_spread < base.credit_spread - 1e-9
        # 固定股權波動度時，負債增加不一定使利差上升，但違約機率一定上升
        mistakes += merton(50, 0.4, debt * 1.1, r, t).default_probability < base.default_probability - 1e-9
        mistakes += base.credit_spread < 0
    mistakes += merton(50, 0.4, 0.0, 0.015, 3).credit_spread != 0
    return {"merton_literature": literature, "merton_round_trip": worst, "merton_order_violations": mistakes}


# ---------------------------------------------------------------- 違約模型


def default_checks(seed: int) -> dict:
    bond, market, _ = literature_case()
    # Ayache et al. (2003) 表 2、表 3，回收率為 0，違約強度 2%
    published = [
        (price_bond(bond, market, model=DefaultModel(recovery=0.0, stock_drop=drop)).price, value)
        for drop, value in ((0.0, 124.9178), (1.0, 122.7316))
    ]
    published.append(
        (price_bond(bond, replace(market, credit_spread=0.0), model=DefaultModel(0.0, 0.0)).price, 125.9529)
    )
    rng = random.Random(seed)

    closed = 0.0
    from .standards import european

    for _ in range(30):
        # 只能到期轉換、回收率 0：存活部分是利率換成 r+pη、再乘存活機率的歐式價格，另加違約時換得的股票
        t, drop, p, q = rng.uniform(0.5, 5), rng.random(), rng.uniform(0.005, 0.08), rng.uniform(0, 0.03)
        m = Market(50 * rng.uniform(0.6, 1.5), rng.uniform(0.2, 0.6), 0.015, p, q)
        b = Bond(t, 50.0, conversion_start=t)
        shifted = replace(m, risk_free_rate=0.015 + p * drop, credit_spread=0.0)
        alive = european(b, shifted)[0] * math.exp(-(p - p * drop) * t)
        leak = p * (1 - drop) + q
        lost = 2 * m.stock_price * (1 - drop) * p * (1 - math.exp(-leak * t)) / leak
        closed = max(closed, abs(price_bond(b, m, model=DefaultModel(0.0, drop)).price - alive - lost))
    for _ in range(10):
        # 轉換權毫無價值：按回收率折現
        t, recovery, s = rng.uniform(0.5, 5), rng.uniform(0, 0.6), rng.uniform(0.005, 0.05)
        p = s / (1 - recovery)
        y = 0.015 + p
        expected = 100 * math.exp(-y * t) + recovery * 100 * p * (1 - math.exp(-y * t)) / y
        value = price_bond(Bond(t, 1e6), Market(50, 0.3, 0.015, s), model=DefaultModel(recovery, 1.0)).price
        closed = max(closed, abs(value - expected))

    contracts = list(synthetic_contracts(seed, 12))
    model = DefaultModel(recovery=0.4, stock_drop=0.3)
    zero = max(
        abs(
            price_bond(b, replace(m, credit_spread=0.0), model=model).price
            - price_bond(b, replace(m, credit_spread=0.0)).price
        )
        for b, m in contracts
    )
    convergence, violations = 0.0, 0
    for b, m in contracts:
        value = price_bond(b, m, model=model).price
        convergence = max(convergence, abs(value - price_bond(b, m, model=model, refine=3).price))
        plain = price_bond(replace(b, call=None), m, model=model).price
        # 這個模型沒有 TF 的矛盾，有信用利差時大小關係也必須成立
        violations += value > plain + 0.01
        violations += plain < price_bond(replace(b, call=None, puts=()), m, model=model).price - 0.01
        violations += value < b.conversion_ratio * m.stock_price - 1e-9
    return {
        "default_literature": max(abs(a - b) for a, b in published),
        "default_closed_form": closed,
        "default_zero_hazard": zero,
        "default_convergence": convergence,
        "default_violations": violations,
    }


# ---------------------------------------------------------------- 情境


def curve_checks(seed: int) -> dict:
    changes = (-0.2, -0.1, 0.0, 0.1, 0.2)
    worst, seconds = 0.0, 0.0
    timed = 0
    for bond, market in synthetic_contracts(seed, 8):
        stocks = [market.stock_price * (1 + c) for c in changes]
        curve = price_curve(bond, market, stocks)
        for stock, value in zip(stocks, curve, strict=True):
            single = price_bond(bond, replace(market, stock_price=stock))
            worst = max(worst, abs(value.price - single.price), abs(value.delta - single.delta))
        # 只計時最慢的一類：要逐日追蹤連續天數的合約
        if bond.call.consecutive_days > 1 and timed < 2:
            timed += 1
            elapsed = []
            # 共用機器的速度會忽快忽慢，取三次中最快的一次
            for _ in range(3):
                started = time.perf_counter()
                for dv in (-0.05, 0.0, 0.05):
                    for ds in (-0.01, 0.0, 0.01):
                        shifted = replace(
                            market, volatility=market.volatility + dv, credit_spread=max(0.0, market.credit_spread + ds)
                        )
                        price_curve(bond, shifted, stocks)
                elapsed.append(time.perf_counter() - started)
            seconds = max(seconds, min(elapsed))
    return {"curve": worst, "scenario_seconds": seconds}


# ---------------------------------------------------------------- 每日流程


def weekdays(start: date, count: int) -> list[date]:
    days, day = [], start
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day += timedelta(days=1)
    return days


def example() -> tuple[Terms, list[StockDay]]:
    """200 個交易日的虛構股價；第 150 天轉換價由 50 調為 48。"""
    days = weekdays(date(2025, 1, 2), 200)
    closes = simulate_closes(np.random.default_rng(5), 0.35, 199, 1, start=50.0)[0]
    terms = Terms(
        maturity=date(2027, 11, 15),
        conversion_prices=((date(2024, 11, 15), 50.0), (days[150], 48.0)),
        conversion_start=date(2025, 2, 16),
        puts=((date(2026, 11, 15), 101.0),),
        call=CallTerm(date(2025, 2, 16), date(2027, 10, 6), 1.3, 30),
    )
    return terms, [StockDay(d, float(c)) for d, c in zip(days, closes, strict=True)]


def daily_mistakes() -> list[str]:
    terms, history = example()
    inputs = {"risk_free_rate": 0.015, "credit_spread": 0.02}
    today = history[160].date

    def run(h=history, day=today, t=terms):
        return value_day(t, h, day, **inputs)

    base = run()
    found = []

    def check(name, ok):
        if not ok:
            found.append(name)

    changed = [d if d.date <= today else replace(d, close=1.0) for d in history]
    check("用到評價日之後的股價", run(changed) == base and run(history[:161]) == base)
    check(
        "沒有依生效日套用轉換價", base.conversion_price == 48.0 and run(day=history[149].date).conversion_price == 50.0
    )
    split = [replace(d, close=d.close * 2, adjustment_factor=0.5) if d.date < history[100].date else d for d in history]
    check("沒有還原除權息", abs(run(split).volatility - base.volatility) < 1e-9)
    check("沒有用未還原收盤價計算轉換價值", run(split).stock_price == history[160].close)
    late = replace(terms, puts=(*terms.puts, (date(2025, 3, 1), 150.0)))
    check("把過去的賣回日算進去", run(t=late) == base)
    expected = price_bond(
        Bond(
            (terms.maturity - today).days / 365,
            48.0,
            puts=(Put((date(2026, 11, 15) - today).days / 365, 101.0),),
            call=Call(0.0, (date(2027, 10, 6) - today).days / 365, 100.0, 1.3, 30),
        ),
        Market(history[160].close, base.volatility, 0.015, 0.02),
    )
    check("理論價與直接計算不一致", abs(expected.price - base.theoretical_price) < 1e-9)

    def with_run(length, before=40.0):
        closes = [before + 0.5 * (i % 2) for i in range(161 - length)] + [70.0 + 0.5 * (i % 2) for i in range(length)]
        return [StockDay(d.date, c) for d, c in zip(history, closes, strict=False)]

    check("連續達標天數算錯", [run(with_run(k)).days_met for k in (0, 1, 12, 30, 45)] == [0, 1, 12, 30, 30])
    gap = with_run(12)
    gap[155] = replace(gap[155], close=None)
    check("無收盤價的日子仍算達標", run(gap).days_met == 5)
    later = replace(terms, call=replace(terms.call, start=history[157].date))
    check("把贖回期間以前的日子算進達標天數", run(with_run(12), t=later).days_met == 4)

    def rejected(action):
        try:
            action()
        except ValueError:
            return True
        return False

    check("歷史不足仍給波動度", rejected(lambda: run(day=history[40].date)))
    check("到期後仍評價", rejected(lambda: run(t=replace(terms, maturity=today))))
    check("當天沒有股價仍評價", rejected(lambda: run([*history[:160], replace(history[160], close=None)])))
    check("無成交仍計算偏誤", deviation(None, 100.0) is None)
    check("偏誤公式", abs(deviation(96.0, 100.0) + 0.04) < 1e-12)
    return found


def recovered_deviation(seed: int, count: int = 60) -> tuple[float, float]:
    """模擬市場價格一律比真實理論價低 4%，看估計流程能否還原。回傳（平均差距，單檔標準差），百分點。"""
    rng, numbers = np.random.default_rng(seed), random.Random(seed)
    errors = []
    days = weekdays(date(2025, 6, 2), 121)
    today = days[-1]
    for _ in range(count):
        sigma, spread = numbers.uniform(0.2, 0.6), numbers.uniform(0.005, 0.04)
        closes = simulate_closes(rng, sigma, 120, 1, start=numbers.uniform(20, 150), missing=0.03)[0]
        stock = float(closes[-1])
        strike = round(stock / numbers.uniform(0.7, 1.2), 1)
        maturity = today + timedelta(days=numbers.randint(300, 1700))
        call_end = maturity - timedelta(days=40)
        put = today + timedelta(days=numbers.randint(100, 280))
        terms = Terms(
            maturity=maturity,
            conversion_prices=((days[0], strike),),
            conversion_start=days[0],
            puts=((put, 101.0),),
            call=CallTerm(days[-1], call_end, 1.3, 30),
        )
        history = [StockDay(d, None if math.isnan(c) else float(c)) for d, c in zip(days, closes, strict=True)]
        estimate = value_day(terms, history, today, risk_free_rate=0.015, credit_spread=spread)
        truth = price_bond(
            Bond(
                (maturity - today).days / 365,
                strike,
                puts=(Put((put - today).days / 365, 101.0),),
                call=Call(0.0, (call_end - today).days / 365, 100.0, 1.3, 30),
            ),
            Market(stock, sigma, 0.015, spread),
        ).price
        errors.append((deviation(truth * 0.96, estimate.theoretical_price) + 0.04) * 100)
    return abs(float(np.mean(errors))), float(np.std(errors))


# 第一組保留題（種子 2718，波動度 0.27、0.48、0.7）第 4 輪用過後，改用這一組
HOLDOUT = (1618, (0.24, 0.42, 0.75))


def evaluate(seed: int = 116, volatilities=(0.2, 0.35, 0.6)) -> dict:
    result = volatility_checks(seed, volatilities) | merton_checks(seed) | default_checks(seed) | curve_checks(seed)
    details = daily_mistakes()
    result["daily_mistakes"], result["mistake_details"] = len(details), details
    result["recovered_deviation"], result["deviation_noise"] = recovered_deviation(seed)
    result["failed"] = [k for k, limit in LIMITS.items() if not result[k] <= limit]
    return result


if __name__ == "__main__":
    import sys

    outcome = evaluate(*HOLDOUT) if "--holdout" in sys.argv else evaluate()
    for key, limit in LIMITS.items():
        print(f"{'未過' if key in outcome['failed'] else '通過'}  {key:24} {outcome[key]:11.6f}  門檻 {limit}")
    print("\n".join(outcome["mistake_details"]))
    print(f"單檔偏誤的雜訊（標準差）：{outcome['deviation_noise']:.2f} 個百分點")
    sys.exit(bool(outcome["failed"]))
