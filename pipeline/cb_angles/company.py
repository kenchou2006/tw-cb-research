"""公司還不還得起：違約距離、財報評分，和同一家公司所有可轉債的還本時程。"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from statistics import NormalDist

_cdf = NormalDist().cdf


@dataclass(frozen=True)
class DefaultDistance:
    # 公司資產高於負債幾個標準差，愈大愈安全
    distance: float
    # N(−distance)。只能用來排序，不是校準過的違約機率
    score: float


def distance_to_default(
    equity: float, equity_volatility: float, *, current_liabilities: float, noncurrent_liabilities: float, past_return: float
) -> DefaultDistance:
    """Bharath–Shumway（2008）的簡化違約距離，期間一年。

    equity 是股票市值，past_return 是標的股票過去一年的報酬。原文的負債是一年內到期的借款加一半長期借款；
    這裡只有流動負債與非流動負債，會把應付帳款等也算進去，所以距離偏小，只適合同業之間排序。
    """
    debt = current_liabilities + noncurrent_liabilities / 2
    if min(equity, equity_volatility) <= 0 or min(current_liabilities, noncurrent_liabilities) < 0:
        raise ValueError("市值與波動度必須大於 0，負債不可為負")
    if debt == 0:
        raise ValueError("沒有負債，違約距離沒有意義")
    assets = equity + debt
    volatility = equity / assets * equity_volatility + debt / assets * (0.05 + 0.25 * equity_volatility)
    distance = (math.log(assets / debt) + past_return - volatility**2 / 2) / volatility
    return DefaultDistance(distance, _cdf(-distance))


# Altman（2002）：低於 1.10 屬於財務困難
DISTRESS_CUTOFF = 1.10


@dataclass(frozen=True)
class ZScore:
    value: float
    distressed: bool


def z_score(
    *,
    total_assets: float,
    total_liabilities: float,
    current_assets: float,
    current_liabilities: float,
    retained_earnings: float,
    operating_income: float,
) -> ZScore:
    """Altman 的 Z″ 分數，適用非製造業與美國以外的公司；金融業不適用。

    operating_income 是最近四季合計的營業利益，代替原文的稅前息前利益。不要直接放入年初至今的累計數。
    """
    if min(total_assets, total_liabilities) <= 0:
        raise ValueError("資產與負債必須大於 0")
    value = (
        6.56 * (current_assets - current_liabilities) / total_assets
        + 3.26 * retained_earnings / total_assets
        + 6.72 * operating_income / total_assets
        + 1.05 * (total_assets - total_liabilities) / total_liabilities
    )
    return ZScore(value, value < DISTRESS_CUTOFF)


@dataclass(frozen=True)
class IssuerBond:
    """同一家公司的一檔可轉債。價格以面額 100 元為單位，puts 是（賣回日, 賣回價）。"""

    bond_code: str
    outstanding: float
    maturity: date
    # 到期贖回價；不知道時為 None
    redemption: float | None
    puts: tuple[tuple[date, float | None], ...] = ()
    # 目前的轉換價值；不知道目前的轉換價時為 None
    conversion_value: float | None = None


@dataclass(frozen=True)
class Repayment:
    bond_code: str
    due: date
    kind: str  # put 或 maturity
    amount: float
    # 轉換價值高於還本金額，持有人多半會轉換；不知道轉換價值時為 None
    likely_converted: bool | None


def repayments(bonds: Iterable[IssuerBond], as_of: date, until: date) -> list[Repayment]:
    """公司從 as_of 到 until 可能要還的錢，依日期排序。每檔只在最早能要回本金的那天算一次，所以是上限。

    和計畫的賣回兌現壓力不同：這裡也算入到期還本。
    """
    found = []
    for bond in bonds:
        dates = [("put", day, price) for day, price in bond.puts if day >= as_of]
        kind, due, price = min([*dates, ("maturity", bond.maturity, bond.redemption)], key=lambda x: x[1])
        if not as_of <= due <= until:
            continue
        if price is None:
            raise ValueError(f"{bond.bond_code} 不知道還本價格")
        converted = None if bond.conversion_value is None else bond.conversion_value > price
        found.append(Repayment(bond.bond_code, due, kind, bond.outstanding * price / 100, converted))
    return sorted(found, key=lambda x: (x.due, x.bond_code))


@dataclass(frozen=True)
class Coverage:
    total: float
    excluding_likely_converted: float
    share_of_current_assets: float
    exceeds_working_capital: bool


def coverage(due: Sequence[Repayment], *, current_assets: float, current_liabilities: float) -> Coverage:
    """還本金額的上限，和流動資產、營運資金比較。

    一年內到期或可賣回的公司債通常已列在流動負債，所以超過營運資金是警訊，不等於還不出來。
    """
    if current_assets <= 0:
        raise ValueError("流動資產必須大於 0")
    total = sum(x.amount for x in due)
    remaining = sum(x.amount for x in due if not x.likely_converted)
    return Coverage(total, remaining, total / current_assets, total > current_assets - current_liabilities)


def gaps_within_issuer(values: Mapping[str, float], issuers: Mapping[str, str]) -> dict[str, float]:
    """每檔債券的數值，減去同一家公司其他債券的平均；只有一檔的公司不列入。

    公司的財務狀況相同，所以差距來自條款、擔保、流動性或錯價。values 可以放隱含利差、隱含波動度或偏誤。
    """
    groups = defaultdict(list)
    for code in values:
        groups[issuers[code]].append(code)
    return {
        code: values[code] - (sum(values[c] for c in codes) - values[code]) / (len(codes) - 1)
        for codes in groups.values()
        if len(codes) > 1
        for code in codes
    }
