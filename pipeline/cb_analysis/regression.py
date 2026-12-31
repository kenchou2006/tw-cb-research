"""固定效果迴歸與群聚標準誤。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy import stats


@dataclass(frozen=True)
class Fit:
    names: tuple[str, ...]
    coefficients: np.ndarray
    covariance: np.ndarray
    # 群組數較少的一邊減 1，用來查 t 分布
    degrees: int
    observations: int
    # 吸收固定效果之後的解釋力
    r_squared: float

    @property
    def standard_errors(self) -> np.ndarray:
        return np.sqrt(np.diag(self.covariance))

    def table(self, level: float = 0.95) -> pd.DataFrame:
        error = self.standard_errors
        t = self.coefficients / error
        width = stats.t.ppf((1 + level) / 2, self.degrees) * error
        return pd.DataFrame(
            {
                "coefficient": self.coefficients,
                "standard_error": error,
                "t": t,
                "p": 2 * stats.t.sf(np.abs(t), self.degrees),
                "low": self.coefficients - width,
                "high": self.coefficients + width,
            },
            index=list(self.names),
        )

    def wald(self, names: Sequence[str]) -> tuple[float, float]:
        """這些係數是否同時為 0：F 統計量與 p 值。"""
        index = [self.names.index(name) for name in names]
        b = self.coefficients[index]
        f = float(b @ np.linalg.pinv(self.covariance[np.ix_(index, index)]) @ b) / len(index)
        return f, float(stats.f.sf(f, len(index), self.degrees))


def codes(values) -> np.ndarray:
    return pd.factorize(pd.Series(np.asarray(values)))[0]


def demean(matrix: np.ndarray, groups: Sequence[np.ndarray], tolerance: float = 1e-10) -> np.ndarray:
    """扣除一個或多個固定效果；多個時輪流扣到不再變動。"""
    out = matrix - matrix.mean(axis=0)
    counts = [np.bincount(g) for g in groups]
    for _ in range(1000 if len(groups) > 1 else 1):
        before = out
        for group, count in zip(groups, counts, strict=True):
            means = np.stack([np.bincount(group, column) for column in out.T], axis=1) / count[:, None]
            out = out - means[group]
        if len(groups) < 2 or np.abs(out - before).max() < tolerance * (1 + np.abs(matrix).max()):
            break
    else:
        raise ValueError("固定效果沒有收斂")
    return out


def cluster_meat(scores: np.ndarray, group: np.ndarray) -> np.ndarray:
    size = group.max() + 1
    sums = np.stack([np.bincount(group, column, minlength=size) for column in scores.T], axis=1)
    return sums.T @ sums * size / (size - 1)


def time_meat(scores: np.ndarray, dates: np.ndarray, lags: int) -> np.ndarray:
    """Driscoll–Kraay：每天先加總，再計入前後 lags 天的相關（Bartlett 權重）。dates 必須依時間編號。"""
    size = dates.max() + 1
    daily = np.stack([np.bincount(dates, column, minlength=size) for column in scores.T], axis=1)
    meat = daily.T @ daily
    for lag in range(1, min(lags, size - 1) + 1):
        cross = daily[lag:].T @ daily[:-lag]
        meat += (1 - lag / (lags + 1)) * (cross + cross.T)
    return meat * size / (size - 1)


def fit(
    data: pd.DataFrame,
    outcome: str,
    regressors: Sequence[str],
    *,
    absorb: Sequence[str] = (),
    bond: str = "bond_code",
    date: str = "trade_date",
    overlap: int = 0,
) -> Fit:
    """最小平方法。標準誤以債券與日期雙向群聚。

    absorb 是要吸收的固定效果欄位；沒有時加入常數項。
    overlap 是結果變數跨越的天數：觀察期間重疊時，不同債券在相鄰日期的誤差也會相關，雙向群聚沒有涵蓋，
    所以另算 Driscoll–Kraay 標準誤，每個係數取較大者。
    """
    columns = [outcome, *regressors]
    used = data.dropna(subset=columns)
    y_x = used[columns].to_numpy(float)
    if not np.isfinite(y_x).all():
        raise ValueError("資料有無限大的數字")
    y_x = demean(y_x, [codes(used[name]) for name in absorb])
    y, x = y_x[:, 0], y_x[:, 1:]
    scale = x.std(axis=0)
    if (scale < 1e-12).any():
        fixed = [name for name, value in zip(regressors, scale, strict=True) if value < 1e-12]
        raise ValueError(f"變數沒有變動，或被固定效果完全吸收：{'、'.join(fixed)}")
    z = x / scale
    if np.linalg.cond(z) > 1e8:
        raise ValueError("變數之間完全共線")
    bread = np.linalg.inv(z.T @ z)
    b = bread @ (z.T @ y)
    residual = y - z @ b
    scores = z * residual[:, None]
    bonds, dates = codes(used[bond]), np.unique(used[date], return_inverse=True)[1]
    if min(bonds.max(), dates.max()) < 1:
        raise ValueError("至少需要兩檔債券與兩個日期")
    both = cluster_meat(scores, bonds) + cluster_meat(scores, dates)
    both -= cluster_meat(scores, codes(bonds.astype(np.int64) * (dates.max() + 1) + dates))
    covariance = positive(bread @ both @ bread)
    if overlap:
        other = positive(bread @ time_meat(scores, dates, overlap) @ bread)
        ratio = np.sqrt(np.maximum(1, np.diag(other) / np.maximum(np.diag(covariance), 1e-300)))
        covariance = covariance * np.outer(ratio, ratio)
    unit = np.outer(1 / scale, 1 / scale)
    # 重疊的期間不能當成獨立的日期，自由度依不重疊的段數計算
    periods = (dates.max() + 1) // (overlap + 1)
    return Fit(
        names=tuple(regressors),
        coefficients=b / scale,
        covariance=covariance * unit,
        degrees=max(1, min(bonds.max() + 1, periods) - 1),
        observations=len(used),
        r_squared=float(1 - residual @ residual / (y @ y)),
    )


def positive(matrix: np.ndarray) -> np.ndarray:
    """雙向群聚相減後可能不是正定，把負的特徵值改為 0（Cameron、Gelbach 與 Miller，2011）。"""
    values, vectors = np.linalg.eigh((matrix + matrix.T) / 2)
    return vectors @ np.diag(np.maximum(values, 0)) @ vectors.T
