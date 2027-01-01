"""把合約條款換成模型容易學的數字。

除了原始條款，也給模型幾個一條公式就能算出的近似價格當提示，模型只要學「近似價格和理論價差多少」。
"""

from __future__ import annotations

import numpy as np
from scipy.special import ndtr

from .contracts import TRIGGER, TRIGGER_DAYS

TRADING_DAYS = 244


def european(value, strike, years, volatility, rate, spread):
    """只能在 years 年後選擇「拿回 strike 元」或「轉換」的價格，是 TF 模型的解析解。"""
    width = volatility * np.sqrt(np.maximum(years, 1e-4))
    d1 = (np.log(value / strike) + rate * years) / width + width / 2
    return strike * np.exp(-(rate + spread) * years) * ndtr(width - d1) + value * ndtr(d1)


def features(rows: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """回傳（特徵, 近似價格）。模型學的是理論價減去近似價格。"""
    value, volatility, rate, spread, maturity, redemption, put_time, put_price, lock, days_met = rows.T
    has_put = put_price > 0
    put_time = np.where(has_put, put_time, 0.0)
    strike = np.where(has_put, put_price, 100.0)
    at_maturity = european(value, redemption, maturity, volatility, rate, spread)
    at_put = np.where(has_put, european(value, strike, put_time, volatility, rate, spread), value)
    hint = np.maximum(at_maturity, at_put)
    # 不轉換時，賣回或到期拿回的錢折算成今天的價值
    maturity_floor = redemption * np.exp(-(rate + spread) * maturity)
    put_floor = np.where(has_put, strike * np.exp(-(rate + spread) * put_time), 0.0)
    floor = np.maximum(maturity_floor, put_floor)
    to_trigger = np.log(value / TRIGGER)
    days_left = np.maximum(TRIGGER_DAYS - days_met, 1) / TRADING_DAYS
    columns = [
        np.log(value / 100), volatility, rate, spread, maturity, np.log(maturity), redemption - 100,
        has_put, put_time, np.sqrt(put_time), np.where(has_put, put_price - 100, 0.0), lock,
        days_met / TRIGGER_DAYS, np.sqrt(days_left), value >= TRIGGER,
        volatility * np.sqrt(maturity), volatility * np.sqrt(put_time),
        maturity_floor / 100, put_floor / 100, floor / 100, np.log(value / floor),
        at_maturity / 100, at_put / 100, hint / 100,
        np.tanh(to_trigger / (volatility * np.sqrt(maturity))),
        np.tanh(to_trigger / (volatility * np.sqrt(days_left))),
    ]  # fmt: skip
    return np.column_stack(columns).astype(float), hint
