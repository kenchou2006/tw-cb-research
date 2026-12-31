"""可轉債條款與市場輸入。時間一律以「距評價日幾年」表示，價格以面額 100 元為單位。"""

from __future__ import annotations

import math
from dataclasses import dataclass

# 2021–2026 年平均每年約 244 個交易日
TRADING_DAYS_PER_YEAR = 244


@dataclass(frozen=True)
class Put:
    """投資人賣回權。有票息時 price 為除息價，另加應計利息。"""

    time: float
    price: float


@dataclass(frozen=True)
class Call:
    """發行人贖回權。

    trigger_ratio：股價須達轉換價的幾倍（臺灣常見 1.3）；None 表示隨時可贖回。
    consecutive_days：收盤價須連續幾個交易日達門檻；1 表示一碰到就可贖回。
    days_met：到評價日為止（含當日）已連續達到幾天。
    """

    start: float
    end: float
    price: float = 100.0
    trigger_ratio: float | None = 1.3
    consecutive_days: int = 1
    days_met: int = 0


@dataclass(frozen=True)
class Bond:
    maturity: float
    conversion_price: float
    face: float = 100.0
    redemption: float = 100.0
    # 每次票息金額與付息時間
    coupon: float = 0.0
    coupon_times: tuple[float, ...] = ()
    # 付息間隔（年），用來計算應計利息
    coupon_period: float = 0.0
    puts: tuple[Put, ...] = ()
    call: Call | None = None
    conversion_start: float = 0.0
    conversion_end: float | None = None

    @property
    def conversion_ratio(self) -> float:
        return self.face / self.conversion_price


@dataclass(frozen=True)
class Market:
    stock_price: float
    volatility: float
    risk_free_rate: float
    credit_spread: float
    dividend_yield: float = 0.0


@dataclass(frozen=True)
class DefaultModel:
    """Ayache–Forsyth–Vetzal（2003）違約模型的設定。

    違約強度由信用利差換算：利差 ÷（1 − recovery）。
    違約時投資人拿回 recovery × 面額，或轉換為已下跌 stock_drop 比例的股票，取較高者。
    """

    recovery: float
    stock_drop: float

    def __post_init__(self) -> None:
        if not (0 <= self.recovery < 1 and 0 <= self.stock_drop <= 1):
            raise ValueError("回收率必須在 0 以上、1 以下（不含 1），股價跌幅必須在 0 到 1 之間")


@dataclass(frozen=True)
class Valuation:
    price: float
    # price = debt + equity。使用違約模型時，違約時取得的價值計入 equity
    debt: float
    equity: float
    # 對轉換價值的敏感度，與資料表 core.valuation.delta 同定義
    delta: float


def validate(bond: Bond, market: Market) -> None:
    numbers = [
        bond.maturity, bond.conversion_price, bond.face, bond.redemption, bond.coupon,
        market.stock_price, market.volatility, market.risk_free_rate,
        market.credit_spread, market.dividend_yield,
    ]  # fmt: skip
    if not all(math.isfinite(x) for x in numbers):
        raise ValueError("輸入必須是有限的數字")
    if min(bond.maturity, bond.conversion_price, bond.face, market.stock_price, market.volatility) <= 0:
        raise ValueError("剩餘年限、轉換價、面額、股價、波動度必須大於 0")
    if market.credit_spread < 0:
        raise ValueError("信用利差不可為負")
    if any(not 0 <= p.time <= bond.maturity for p in bond.puts):
        raise ValueError("賣回日必須在評價日與到期日之間")
    if any(not 0 < t <= bond.maturity for t in bond.coupon_times):
        raise ValueError("付息日必須在評價日之後、到期日以前")
    if bond.coupon and bond.coupon_times and bond.coupon_period <= 0:
        raise ValueError("有票息時必須提供 coupon_period")
    call = bond.call
    if call is None:
        return
    if not call.start <= call.end <= bond.maturity:
        raise ValueError("贖回期間必須在到期日以前，且開始日不晚於結束日")
    if call.trigger_ratio is not None and call.trigger_ratio <= 0:
        raise ValueError("贖回門檻必須大於 0")
    if call.consecutive_days < 1 or not 0 <= call.days_met <= call.consecutive_days:
        raise ValueError("連續天數設定不合理")
    if call.days_met and call.trigger_ratio is not None:
        if market.stock_price < call.trigger_ratio * bond.conversion_price * (1 - 1e-9):
            raise ValueError("股價低於贖回門檻時，已連續達標天數必須是 0")
