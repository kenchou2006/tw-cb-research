"""產生 references.json：QuantLib 的 TF 樹狀模型，以及連續 30 日贖回條款的蒙地卡羅。

需要另外安裝 QuantLib。平常測試只讀 references.json，不需要重跑。
"""

import json
import math
import sys
from pathlib import Path

import numpy as np
import QuantLib as ql

DAYS = 244


def quantlib_price(c: dict, steps: int) -> float:
    today = ql.Date(2, 1, 2026)
    ql.Settings.instance().evaluationDate = today
    count = ql.Actual365Fixed()
    end = today + round(365 * c["years"])

    def curve(rate):
        return ql.YieldTermStructureHandle(ql.FlatForward(today, rate, count))

    process = ql.BlackScholesMertonProcess(
        ql.QuoteHandle(ql.SimpleQuote(c["stock"])),
        curve(c["dividend"]),
        curve(0.015),
        ql.BlackVolTermStructureHandle(ql.BlackConstantVol(today, ql.NullCalendar(), c["vol"], count)),
    )
    calls = ql.CallabilitySchedule()
    if c["put_time"]:
        price = ql.BondPrice(c["put_price"], ql.BondPrice.Clean)
        calls.append(ql.Callability(price, ql.Callability.Put, today + round(365 * c["put_time"])))
    if c["call"]:
        for day in range(1, round(365 * c["years"])):
            calls.append(ql.SoftCallability(ql.BondPrice(100.0, ql.BondPrice.Clean), today + day, 1.3))
    schedule = ql.Schedule(today, end, ql.Period(ql.Once), ql.NullCalendar(), ql.Unadjusted, ql.Unadjusted,
                           ql.DateGeneration.Backward, False)  # fmt: skip
    bond = ql.ConvertibleZeroCouponBond(ql.AmericanExercise(today, end), 2.0, calls, today, 0, count, schedule, 100.0)
    bond.setPricingEngine(
        ql.BinomialCRRConvertibleEngine(process, steps, ql.QuoteHandle(ql.SimpleQuote(c["spread"])))
    )
    return bond.NPV()


def quantlib_reference(c: dict) -> tuple[float, float]:
    """多個步數的平均與標準誤。

    TF 模型在轉換邊界上會把債券部分歸零，結果隨步數小幅跳動，單一步數不能當參考值。
    步數另外挑選，讓賣回日與贖回門檻都落在節點上；門檻落在節點之間時誤差可達 0.7 元。
    """
    unit = {None: 1, 2: 3, 3: 5}[c["put_time"]]
    if c["call"]:
        # 每步都要有可贖回日，所以步數不超過日曆天數
        width = math.log(65 / c["stock"]) / (c["vol"] * math.sqrt(c["years"]))
        aligned = [int((m / width) ** 2) // unit * unit for m in range(1, 200)]
        prices = [quantlib_price(c, n) for n in aligned if 250 < n < 365 * c["years"]]
    else:
        steps = [n // unit * unit for n in range(3000, 6000, 101)]
        prices = [(quantlib_price(c, n) + quantlib_price(c, n + unit)) / 2 for n in steps]
    return round(float(np.mean(prices)), 4), round(float(np.std(prices, ddof=1) / math.sqrt(len(prices))), 4)


def monte_carlo(c: dict, paths: int = 1_000_000, seed: int = 7) -> tuple[float, float]:
    """每日收盤、連續 30 日達轉換價 1.3 倍即贖回（投資人改為轉換）；無信用利差與股利，故不會提前自願轉換。

    用到期才轉換的解析解當控制變量。
    """
    rng = np.random.default_rng(seed)
    n = round(c["years"] * DAYS)
    dt, r, vol = c["years"] / n, 0.015, c["vol"]
    batches = []
    for _ in range(10):
        half = paths // 20
        x = np.full(2 * half, math.log(c["stock"] / 50.0))
        run = np.full(2 * half, c["days_met"])
        alive, payoff = np.ones(2 * half, bool), np.zeros(2 * half)
        for i in range(1, n + 1):
            z = rng.standard_normal(half)
            x += (r - vol * vol / 2) * dt + vol * math.sqrt(dt) * np.concatenate([z, -z])
            t = i * dt
            if c["start"] - 1e-9 <= t <= c["end"] + 1e-9:
                run = np.where(x >= math.log(1.3), run + 1, 0)
                hit = alive & (run >= 30)
                payoff[hit] = 100 * np.exp(x[hit]) * math.exp(-r * t)
                alive &= ~hit
        terminal = 100 * np.maximum(np.exp(x), 1.0) * math.exp(-r * c["years"])
        payoff[alive] = terminal[alive]
        y, k = (payoff[:half] + payoff[half:]) / 2, (terminal[:half] + terminal[half:]) / 2
        beta = np.cov(y, k)[0, 1] / k.var()
        sd = vol * math.sqrt(c["years"])
        d1 = (math.log(c["stock"] / 50.0) + r * c["years"]) / sd + sd / 2
        cdf = lambda v: 0.5 * math.erfc(-v / math.sqrt(2))  # noqa: E731
        exact = 2 * c["stock"] * cdf(d1) + 100 * math.exp(-r * c["years"]) * cdf(sd - d1)
        batches.append(y.mean() - beta * (k.mean() - exact))
    return float(np.mean(batches)), float(np.std(batches, ddof=1) / math.sqrt(len(batches)))


def case(stock, vol, years, spread=0.02, dividend=0.0, put_time=None, put_price=None, call=False):
    return dict(stock=stock, vol=vol, years=years, spread=spread, dividend=dividend,
                put_time=put_time, put_price=put_price, call=call)  # fmt: skip


def path(stock, vol, years, start=0.0, days_met=0):
    return dict(stock=stock, vol=vol, years=years, start=start, end=years - 40 / 365, days_met=days_met)


if __name__ == "__main__":
    quantlib = [
        case(50, 0.3, 3), case(35, 0.45, 3), case(70, 0.3, 5, spread=0.05), case(50, 0.25, 1, dividend=0.05),
        case(40, 0.35, 3, put_time=2, put_price=101), case(55, 0.4, 5, 0.04, put_time=3, put_price=102),
        case(45, 0.3, 3, call=True), case(48, 0.35, 5, call=True),
        case(50, 0.4, 3, 0.03, put_time=2, put_price=101, call=True),
    ]  # fmt: skip
    for c in quantlib:
        c["price"], c["standard_error"] = quantlib_reference(c)
        print(c)
    if "--quantlib-only" in sys.argv:
        target = Path(__file__).parent / "references.json"
        target.write_text(json.dumps(json.loads(target.read_text()) | {"quantlib": quantlib}, indent=1) + "\n")
        sys.exit()
    groups = {
        "path_dependent_call": [
            path(50, 0.35, 3), path(60, 0.35, 3), path(66, 0.3, 1.5, days_met=15), path(45, 0.5, 4.5, start=0.2),
        ],
        "path_dependent_call_holdout": [path(55, 0.27, 2.3), path(68, 0.42, 3.6, days_met=8), path(40, 0.55, 1.2)],
    }  # fmt: skip
    for cases in groups.values():
        for c in cases:
            price, error = monte_carlo(c)
            c["price"], c["standard_error"] = round(price, 4), round(error, 4)
            print(c)
    target = Path(__file__).parent / "references.json"
    target.write_text(json.dumps({"quantlib": quantlib, **groups}, indent=1) + "\n")
