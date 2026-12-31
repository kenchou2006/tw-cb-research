"""理論價計算的檢驗標準。

在第一版程式之前就訂好，改進期間不得更動題目或門檻；若標準本身有錯，要在
IMPROVEMENT_LOG.md 寫明原因並重跑所有版本。全部是虛構合約或文獻範例，不是真實行情。
"""

from __future__ import annotations

import json
import math
import random
import time
from dataclasses import replace
from itertools import product
from pathlib import Path
from statistics import NormalDist

from cb_pricing import Bond, Call, Market, Put, price_bond

REFERENCES = json.loads((Path(__file__).parent / "references.json").read_text())
N = NormalDist().cdf

# 每項的門檻，單位除另註明外都是「元／面額 100 元」
LIMITS = {
    "closed_form": 0.02,
    "closed_form_delta": 0.005,
    "straight_bond": 0.005,
    "literature": 0.05,
    "quantlib": 0.05,
    "pde": 0.05,
    "convergence": 0.05,
    "path_dependent_call": 0.15,
    "violations": 0,
    "milliseconds": 100,
}


def european(bond: Bond, m: Market) -> tuple[float, float]:
    """只能在到期日轉換、無賣回與贖回時的 TF 解析解，回傳（價格，對轉換價值的 delta）。"""
    cv, t, sd = bond.conversion_ratio * m.stock_price, bond.maturity, m.volatility * math.sqrt(bond.maturity)
    d1 = (math.log(cv / bond.redemption) + (m.risk_free_rate - m.dividend_yield) * t) / sd + sd / 2
    d2 = d1 - sd
    pdf = NormalDist().pdf
    debt_pv = bond.redemption * math.exp(-(m.risk_free_rate + m.credit_spread) * t)
    q = math.exp(-m.dividend_yield * t)
    price = debt_pv * N(-d2) + cv * q * N(d1)
    delta = q * N(d1) + q * pdf(d1) / sd - debt_pv * pdf(d2) / (cv * sd)
    return price, delta


def closed_form_cases(seed: int | None = None):
    if seed is None:
        grid = product((0.7, 1.0, 1.4), (1.0, 3.0, 5.0), (0.2, 0.45), (0.0, 0.02, 0.05), (0.0, 0.03))
    else:
        rng = random.Random(seed)
        grid = [
            (
                rng.uniform(0.5, 1.8),
                rng.uniform(0.3, 5),
                rng.uniform(0.15, 0.6),
                rng.uniform(0, 0.06),
                rng.uniform(0, 0.05),
            )
            for _ in range(60)
        ]
    for moneyness, t, vol, spread, q in grid:
        yield Bond(t, 50.0, conversion_start=t), Market(50.0 * moneyness, vol, 0.015, spread, q)


def straight_bond_cases():
    """轉換權毫無價值時，價格應等於把每次現金流與賣回權直接折現。"""
    for t, put_time, put_price, coupon in (
        (3.0, None, 0, 0), (2.37, 1.13, 101.5, 0), (4.71, 1.717, 100.75, 0),
        (4.71, 2.717, 103.03, 0), (0.41, 0.093, 100.2, 0), (2.9, None, 0, 1.0),
    ):  # fmt: skip
        times = tuple(x for x in (0.4, 0.9, 1.4, 1.9, 2.4, 2.9) if coupon)
        bond = Bond(
            t, 1e6, coupon=coupon, coupon_times=times, coupon_period=0.5 if coupon else 0,
            puts=(Put(put_time, put_price),) if put_time else (),
        )  # fmt: skip
        market = Market(50.0, 0.3, 0.015, 0.03)
        y = 0.045
        value = 100 * math.exp(-y * t) + sum(coupon * math.exp(-y * x) for x in times)
        if put_time:
            value = max(value, put_price * math.exp(-y * put_time))
        yield bond, market, value


def literature_case():
    """Ayache, Forsyth & Vetzal (2003) 表 1 的合約；TF 模型在 S=100 收斂到約 123.97。"""
    times = tuple(0.5 * i for i in range(1, 11))
    bond = Bond(
        5.0, 100.0, coupon=4.0, coupon_times=times, coupon_period=0.5,
        puts=(Put(3.0, 105.0),), call=Call(2.0, 5.0, 110.0, trigger_ratio=None),
    )  # fmt: skip
    return bond, Market(100.0, 0.2, 0.05, 0.02), 123.97


def reference_bond(c: dict) -> tuple[Bond, Market]:
    bond = Bond(
        c["years"], 50.0,
        puts=(Put(c["put_time"], c["put_price"]),) if c["put_time"] else (),
        call=Call(0.0, c["years"], 100.0, 1.3) if c["call"] else None,
    )  # fmt: skip
    return bond, Market(c["stock"], c["vol"], 0.015, c["spread"], c["dividend"])


def synthetic_contracts(seed: int, count: int):
    """仿臺灣條款的虛構合約，日期刻意不落在整數格點。"""
    rng = random.Random(seed)
    for _ in range(count):
        t = rng.uniform(0.3, 5.0)
        puts = (Put(rng.uniform(0.1, 0.9) * t, rng.uniform(100, 103)),) if rng.random() < 0.6 else ()
        call = Call(rng.choice([0.0, 0.2]), t - 40 / 365, 100.0, 1.3, rng.choice([1, 30]))
        bond = Bond(t, 50.0, puts=puts, call=call, redemption=rng.choice([100.0, 101.5]))
        yield (
            bond,
            Market(
                50.0 * rng.uniform(0.5, 1.25), rng.uniform(0.15, 0.6), rng.uniform(0.01, 0.02), rng.uniform(0.0, 0.05)
            ),
        )


def violations(seed: int, count: int = 25) -> list[str]:
    """一定要成立的大小關係。只列 TF 模型下成立的。

    利差大於 0 時，TF 模型可能讓可贖回的債券略貴、波動度上升卻變便宜，所以這幾項只在利差為 0 時檢查。
    """
    found, tolerance = [], 0.01
    for i, (bond, m) in enumerate(synthetic_contracts(seed, count)):
        plain = replace(bond, call=None)
        base, callable_ = price_bond(plain, m).price, price_bond(bond, m)
        no_spread = replace(m, credit_spread=0.0)
        checks = {
            "低於轉換價值": callable_.price >= bond.conversion_ratio * m.stock_price - 1e-9,
            "拆分加總不等於價格": abs(callable_.debt + callable_.equity - callable_.price) < 1e-9,
            "可贖回反而較貴": price_bond(bond, no_spread).price <= price_bond(plain, no_spread).price + tolerance,
            "股價上漲反而較便宜": price_bond(plain, replace(m, stock_price=m.stock_price * 1.02)).price
            >= base - tolerance,
            "利差擴大反而較貴": price_bond(plain, replace(m, credit_spread=m.credit_spread + 0.01)).price
            <= base + tolerance,
            "波動度上升反而較便宜": price_bond(plain, replace(no_spread, volatility=m.volatility + 0.02)).price
            >= price_bond(plain, no_spread).price - tolerance,
            "可賣回反而較便宜": price_bond(plain, no_spread).price
            >= price_bond(replace(plain, puts=()), no_spread).price - tolerance,
            "連續天數較長反而較便宜": price_bond(
                replace(bond, call=replace(bond.call, consecutive_days=30)), no_spread
            ).price
            >= price_bond(replace(bond, call=replace(bond.call, consecutive_days=1)), no_spread).price - tolerance,
        }
        found += [f"合約 {i}：{name}" for name, ok in checks.items() if not ok]
    return found


def evaluate(seed: int = 116, holdout: bool = False) -> dict:
    """回傳每項的最大誤差。holdout=True 只用來做改進結束後的最後檢查。"""
    result: dict = {}
    price_errors, delta_errors = [], []
    for bond, m in closed_form_cases(seed if holdout else None):
        expected, value = european(bond, m), price_bond(bond, m)
        price_errors.append(abs(value.price - expected[0]))
        delta_errors.append(abs(value.delta - expected[1]))
    result["closed_form"], result["closed_form_delta"] = max(price_errors), max(delta_errors)
    result["straight_bond"] = max(abs(price_bond(b, m).price - v) for b, m, v in straight_bond_cases())
    bond, m, expected = literature_case()
    result["literature"] = abs(price_bond(bond, m).price - expected)
    for group in ("quantlib", "pde"):
        cases = REFERENCES["pde_holdout" if holdout and group == "pde" else group]
        result[group] = max(abs(price_bond(*reference_bond(c)).price - c["price"]) for c in cases)
    contracts = list(synthetic_contracts(seed, 25))
    result["convergence"] = max(abs(price_bond(b, m).price - price_bond(b, m, refine=4).price) for b, m in contracts)
    group = "path_dependent_call_holdout" if holdout else "path_dependent_call"
    result["path_dependent_call"] = max(
        abs(price_bond(Bond(c["years"], 50.0, call=Call(c["start"], c["end"], 100.0, 1.3, 30, c["days_met"])),
                       Market(c["stock"], c["vol"], 0.015, 0.0)).price - c["price"])
        for c in REFERENCES[group]
    )  # fmt: skip
    details = violations(seed)
    result["violations"], result["violation_details"] = len(details), details
    started = time.perf_counter()
    for b, m in contracts:
        price_bond(b, m)
    result["milliseconds"] = (time.perf_counter() - started) / len(contracts) * 1000
    result["failed"] = [k for k, limit in LIMITS.items() if result[k] > limit]
    return result


if __name__ == "__main__":
    import sys

    # 種子 2026 是第一組保留題，第 5 輪用過後改用新的
    seed, holdout = (31415, True) if "--holdout" in sys.argv else (116, False)
    outcome = evaluate(seed, holdout)
    for key, limit in LIMITS.items():
        print(f"{'未過' if key in outcome['failed'] else '通過'}  {key:22} {outcome[key]:9.4f}  門檻 {limit}")
    print("\n".join(outcome["violation_details"]))
    sys.exit(bool(outcome["failed"]))
