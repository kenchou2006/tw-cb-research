"""產生 references.json：QuantLib、有限差分法，以及連續 30 日贖回條款的蒙地卡羅。

QuantLib 的可轉債模型用「轉換機率」混合折現率，和 TF（1998）把價值拆成債券與股權
分開折現不同，只有信用利差為 0 時兩者相同，所以只用來檢查利差為 0 的案例。
有利差的案例改用這裡另寫的有限差分法，並先以文獻數值驗證過。

需要另外安裝 QuantLib 與 SciPy。平常測試只讀 references.json，不需要重跑。
"""

import json
import math
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import QuantLib as ql
from scipy.linalg import solve_banded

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
    bond.setPricingEngine(ql.BinomialCRRConvertibleEngine(process, steps, ql.QuoteHandle(ql.SimpleQuote(c["spread"]))))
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
        steps = [n // unit * unit for n in range(3000, 4000, 101)]
        prices = [(quantlib_price(c, n) + quantlib_price(c, n + unit)) / 2 for n in steps]
    return round(float(np.mean(prices)), 4), round(float(np.std(prices, ddof=1) / math.sqrt(len(prices))), 4)


def pinned(bands: np.ndarray, rows: np.ndarray) -> np.ndarray:
    """把指定列改成「值等於右手邊」。"""
    out = bands.copy()
    out[1, rows] = 1
    out[0, 1:][rows[:-1]] = 0
    out[2, :-1][rows[1:]] = 0
    return out


def finite_difference(c: dict, steps: int, nodes: int) -> float:
    """TF 偏微分方程的全隱式有限差分解。與二元樹沒有共用任何程式。

    c 除了 case() 的欄位外，可另有 face_call（隨時可贖回的價格）、call_start、coupon。
    """
    r, spread, vol, years = c.get("rate", 0.015), c["spread"], c["vol"], c["years"]
    # x = ln(轉換價值 / 門檻)，讓贖回門檻剛好是格點
    barrier = 130.0
    width = 6 * vol * math.sqrt(years)
    h = 2 * width / nodes
    x = (np.arange(nodes + 1) - nodes // 2) * h
    cv = barrier * np.exp(x)
    dt = years / steps
    drift, diffusion = r - c["dividend"] - vol * vol / 2, vol * vol / 2
    lower, upper = diffusion / h**2 - drift / (2 * h), diffusion / h**2 + drift / (2 * h)

    def matrix(rate):
        bands = np.zeros((3, nodes + 1))
        bands[0, 2:], bands[2, :-2] = -dt * upper, -dt * lower
        bands[1, 1:-1] = 1 + dt * (lower + upper + rate)
        bands[1, 0], bands[1, -1] = 1 + dt * rate, 1
        return bands

    debt_matrix, equity_matrix = matrix(r + spread), matrix(r)
    # 到期時轉換就領不到最後一期票息，與 Ayache et al. (2003) 相同
    coupon = c.get("coupon", 0.0)
    final = 100.0 + coupon
    debt, equity = np.where(cv >= final, 0.0, final), np.where(cv >= final, cv, 0.0)
    # 到期損益的跳動點落在格子中間時取平均
    k = int(np.searchsorted(cv, final))
    weight = (math.log(final / barrier) - (x[k] - h)) / h
    if weight < 0.5:
        share = 0.5 - weight
        debt[k - 1], equity[k - 1] = final * (1 - share), cv[k - 1] * share
    else:
        share = weight - 0.5
        debt[k], equity[k] = final * share, cv[k] * (1 - share)
    put_step = round(c["put_time"] / dt) if c["put_time"] else -1
    for i in range(steps - 1, -1, -1):
        t = i * dt
        interest = coupon * ((t * 2) % 1.0) if coupon and i % (steps // round(2 * years)) else 0.0
        limit = cv.copy()
        always = np.zeros(nodes + 1, bool)
        always[-1] = True
        free_call = c.get("face_call") and t >= c["call_start"] - 1e-9
        if free_call:
            limit = np.maximum(c["face_call"] + interest, cv)
        if c["call"]:
            always |= cv >= barrier * (1 - 1e-12)
        # 受限制的格點（被贖回或轉換）直接寫進方程式，反覆求解到集合不變
        fixed, level = always, np.where(free_call, limit, cv)
        for _ in range(20):
            new_debt = solve_banded((1, 1), pinned(debt_matrix, fixed), np.where(fixed, 0.0, debt))
            new_equity = solve_banded((1, 1), pinned(equity_matrix, fixed), np.where(fixed, level, equity))
            value = new_debt + new_equity
            above, below = value > limit + 1e-9, value < cv - 1e-9
            wanted = fixed | below | (above if free_call else False)
            if (wanted == fixed).all():
                break
            fixed = wanted
        debt, equity = new_debt, new_equity
        if i == put_step:
            exercised = debt + equity < c["put_price"]
            debt, equity = np.where(exercised, c["put_price"], debt), np.where(exercised, 0.0, equity)
        if coupon and i and i % (steps // round(2 * years)) == 0:
            debt = debt + coupon
    target = math.log(c["stock"] * 100 / c.get("conversion_price", 50.0) / barrier)
    return float(np.interp(target, x, debt + equity))


def monte_carlo(c: dict, paths: int = 4_000_000, seed: int = 7) -> tuple[float, float]:
    """每日收盤、連續 30 日達轉換價 1.3 倍即贖回（投資人改為轉換）；無信用利差與股利，故不會提前自願轉換。

    用到期才轉換的解析解當控制變量。
    """
    rng = np.random.default_rng(seed)
    n = round(c["years"] * DAYS)
    dt, r, vol = c["years"] / n, 0.015, c["vol"]
    batches = []
    for _ in range(40):
        half = paths // 80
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


def case(stock, vol, years, spread=0.0, dividend=0.0, put_time=None, put_price=None, call=False):
    return dict(stock=stock, vol=vol, years=years, spread=spread, dividend=dividend,
                put_time=put_time, put_price=put_price, call=call)  # fmt: skip


def path(stock, vol, years, start=0.0, days_met=0):
    return dict(stock=stock, vol=vol, years=years, start=start, end=years - 40 / 365, days_met=days_met)


if __name__ == "__main__":
    quantlib = [
        case(50, 0.3, 3), case(35, 0.45, 3), case(70, 0.3, 5, dividend=0.03), case(50, 0.25, 1, dividend=0.05),
        case(40, 0.35, 3, put_time=2, put_price=101), case(55, 0.4, 5, put_time=3, put_price=102),
        case(45, 0.3, 3, call=True), case(48, 0.35, 5, call=True),
        case(50, 0.4, 3, put_time=2, put_price=101, call=True),
    ]  # fmt: skip
    for c in quantlib:
        c["price"], c["standard_error"] = quantlib_reference(c)
        print(c)
    literature = case(100, 0.2, 5, 0.02, put_time=3, put_price=105) | dict(
        rate=0.05, coupon=4.0, face_call=110.0, call_start=2.0, conversion_price=100.0)  # fmt: skip
    # 可隨時贖回時誤差與步長的平方根成正比，據此外插
    coarse, fine = (finite_difference(literature, n, n) for n in (1000, 2000))
    print("文獻 123.97，有限差分外插", round(fine - (coarse - fine) / (math.sqrt(2) - 1), 3))
    pde = [
        case(50, 0.3, 3, 0.02), case(70, 0.3, 5, 0.05), case(50, 0.25, 1, 0.02, dividend=0.05),
        case(55, 0.4, 5, 0.04, put_time=3, put_price=102), case(48, 0.35, 5, 0.02, call=True),
        case(50, 0.4, 3, 0.03, put_time=2, put_price=101, call=True),
    ]  # fmt: skip
    pde_holdout = [
        case(43, 0.52, 4, 0.045, put_time=2, put_price=101.5), case(61, 0.24, 3, 0.035, call=True),
        case(38, 0.37, 5, 0.03, put_time=3, put_price=103, call=True), case(57, 0.28, 2, 0.05, dividend=0.02),
    ]  # fmt: skip
    # 步數是 3 與 5 的倍數，賣回日剛好落在時間點上
    everything = pde + pde_holdout
    with ProcessPoolExecutor() as pool:
        coarse_prices = pool.map(finite_difference, everything, [1050] * len(everything), [2000] * len(everything))
        fine_prices = pool.map(finite_difference, everything, [2100] * len(everything), [4000] * len(everything))
    for c, coarse, fine in zip(pde + pde_holdout, coarse_prices, fine_prices, strict=True):
        c["price"], c["grid_difference"] = round(fine, 4), round(abs(fine - coarse), 4)
        print(c)
    if "--no-monte-carlo" in sys.argv:
        target = Path(__file__).parent / "references.json"
        target.write_text(
            json.dumps(
                json.loads(target.read_text()) | {"quantlib": quantlib, "pde": pde, "pde_holdout": pde_holdout},
                indent=1,
            )
            + "\n"
        )
        sys.exit()
    groups = {
        "path_dependent_call": [
            path(50, 0.35, 3), path(60, 0.35, 3), path(66, 0.3, 1.5, days_met=15), path(45, 0.5, 4.5, start=0.2),
            # 以下三題原是第一組保留題，第 5 輪用過後併入一般題目
            path(55, 0.27, 2.3), path(68, 0.42, 3.6, days_met=8), path(40, 0.55, 1.2),
        ],
        "path_dependent_call_holdout": [
            path(58, 0.48, 2.7, start=0.15), path(72, 0.33, 4.1, days_met=21), path(47, 0.22, 3.3),
        ],
    }  # fmt: skip
    for cases in groups.values():
        with ProcessPoolExecutor() as pool:
            results = list(pool.map(monte_carlo, cases))
        for c, (price, error) in zip(cases, results, strict=True):
            c["price"], c["standard_error"] = round(price, 4), round(error, 4)
            print(c)
    target = Path(__file__).parent / "references.json"
    target.write_text(
        json.dumps({"quantlib": quantlib, "pde": pde, "pde_holdout": pde_holdout, **groups}, indent=1) + "\n"
    )
