"""把一份可轉債寫成一列數字，並隨機產生虛構合約。"""

from __future__ import annotations

import numpy as np

from cb_pricing import Bond, Call, Market, Put

from .settings import LIMITS

COLUMNS = tuple(LIMITS)
TRIGGER = 130.0
TRIGGER_DAYS = 30
# 贖回期間在到期前 40 天結束
CALL_ENDS_BEFORE_MATURITY = 40 / 365
PRICES_PER_CONTRACT = 16


def to_bond(row: np.ndarray) -> tuple[Bond, Market]:
    """轉換價固定為 100，所以股價就是轉換價值。贖回條款是臺灣常見的「連續 30 日達轉換價 130%」。"""
    value, volatility, rate, spread, maturity, redemption, put_time, put_price, lock, days_met = map(float, row)
    end = maturity - CALL_ENDS_BEFORE_MATURITY
    call = Call(lock, end, 100.0, TRIGGER / 100, TRIGGER_DAYS, int(days_met)) if end > lock else None
    puts = (Put(put_time, put_price),) if put_price else ()
    bond = Bond(maturity, 100.0, redemption=redemption, puts=puts, call=call, conversion_start=lock)
    return bond, Market(value, volatility, rate, spread)


def sample_contract(rng: np.random.Generator) -> np.ndarray:
    """一份虛構合約配上多個目前股價，每列一個股價。"""

    def between(name):
        return rng.uniform(*LIMITS[name])

    shortest, longest = LIMITS["maturity"]
    maturity = between("maturity") if rng.random() < 0.5 else rng.uniform(shortest, min(3.0, longest))
    redemption = 100.0 if rng.random() < 0.5 else between("redemption")
    put_time = put_price = 0.0
    if maturity > 0.6 and rng.random() < 0.65:
        # 賣回日多半在到期前整數年；其餘隨機，讓接近賣回日的情況也夠多
        before_maturity = rng.choice([1.0, 2.0, 3.0])
        put_time = maturity - before_maturity if rng.random() < 0.5 else 0.0
        if put_time < 0.01:
            put_time = rng.uniform(0.01, maturity - 0.25) * (rng.random() if rng.random() < 0.4 else 1.0)
        put_price = 100.0 if rng.random() < 0.4 else between("put_price")
    lock = between("lock") if maturity > 2 and rng.random() < 0.15 else 0.0
    days_met = 0
    if lock == 0 and rng.random() < 0.75:
        # 快滿 30 天時價格變化最劇烈，多抽一些
        days_met = int(rng.integers(24, TRIGGER_DAYS)) if rng.random() < 0.4 else int(rng.integers(0, TRIGGER_DAYS))

    n = PRICES_PER_CONTRACT
    low, high = np.log(LIMITS["conversion_value"])
    values = np.exp(low + (high - low) * (np.arange(n) + rng.random(n)) / n)
    kind = rng.random(n)
    values = np.where(kind < 0.4, rng.uniform(70, 145, n), values)
    values = np.where(kind > 0.85, rng.uniform(TRIGGER, 150, n), values)

    rows = np.empty((n, len(COLUMNS)))
    rows[:, 0] = values
    rows[:, 1:-1] = [
        between("volatility"), between("risk_free_rate"), between("credit_spread"),
        maturity, redemption, put_time, put_price, lock,
    ]  # fmt: skip
    rows[:, -1] = np.where(values >= TRIGGER, days_met, 0)
    return rows


def outside_range(rows: np.ndarray) -> np.ndarray:
    """每列每欄是否超出教材範圍。"""
    low, high = np.array(list(LIMITS.values())).T
    outside = (rows < low - 1e-9) | (rows > high + 1e-9)
    price = COLUMNS.index("put_price")
    # 0 表示沒有賣回權
    outside[:, price] &= rows[:, price] != 0
    return outside
