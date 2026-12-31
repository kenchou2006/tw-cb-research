"""梯度提升樹與線性模型的樣本外比較，並以 SHAP 值說明各變數的貢獻。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import lightgbm as lgb
import numpy as np
import pandas as pd

SETTINGS = {
    "objective": "regression",
    "learning_rate": 0.03,
    "num_leaves": 15,
    "min_data_in_leaf": 100,
    "bagging_fraction": 0.8,
    "bagging_freq": 1,
    "feature_fraction": 0.8,
    "lambda_l2": 1.0,
    "seed": 0,
    "num_threads": 1,
    "deterministic": True,
    "force_row_wise": True,
    "verbose": -1,
}


@dataclass(frozen=True)
class Split:
    train: pd.DataFrame
    validation: pd.DataFrame
    test: pd.DataFrame


def split_by_time(data: pd.DataFrame, train_end, validation_end) -> Split:
    """依日期切分，不隨機抽樣。兩個日期都包含在前一段。"""
    day = data["trade_date"]
    parts = data[day <= train_end], data[(day > train_end) & (day <= validation_end)], data[day > validation_end]
    if any(part.empty for part in parts):
        raise ValueError("訓練、驗證、測試至少有一段沒有資料")
    return Split(*parts)


class Linear:
    """線性模型。缺漏值以訓練期中位數代替，並加上是否缺漏；極端值限制在訓練期的 1% 到 99%。"""

    def __init__(self, features: Sequence[str]):
        self.features = list(features)

    def fit(self, data: pd.DataFrame, target: str) -> Linear:
        x = data[self.features].astype(float)
        self.low, self.high, self.median = x.quantile(0.01), x.quantile(0.99), x.median().fillna(0.0)
        self.missing = [name for name in self.features if x[name].isna().any()]
        design = self._design(data)
        self.mean, self.scale = design.mean(axis=0), design.std(axis=0)
        self.scale[self.scale < 1e-12] = 1.0
        z = np.column_stack([np.ones(len(design)), (design - self.mean) / self.scale])
        self.beta = np.linalg.lstsq(z, data[target].to_numpy(float), rcond=None)[0]
        return self

    def _design(self, data: pd.DataFrame) -> np.ndarray:
        x = data[self.features].astype(float)
        filled = x.clip(self.low, self.high, axis=1).fillna(self.median)
        return np.column_stack([filled.to_numpy(), x[self.missing].isna().to_numpy(float)])

    def predict(self, data: pd.DataFrame) -> np.ndarray:
        return self.beta[0] + (self._design(data) - self.mean) / self.scale @ self.beta[1:]


class Boosted:
    """LightGBM；樹的數量由驗證期決定。"""

    def __init__(self, features: Sequence[str]):
        self.features = list(features)

    def fit(self, train: pd.DataFrame, validation: pd.DataFrame, target: str) -> Boosted:
        first = lgb.Dataset(train[self.features].astype(float), train[target])
        second = lgb.Dataset(validation[self.features].astype(float), validation[target], reference=first)
        stop = lgb.early_stopping(50, verbose=False)
        self.model = lgb.train(SETTINGS, first, num_boost_round=2000, valid_sets=[second], callbacks=[stop])
        return self

    def predict(self, data: pd.DataFrame) -> np.ndarray:
        return self.model.predict(data[self.features].astype(float))

    def explain(self, data: pd.DataFrame) -> tuple[pd.DataFrame, float]:
        """（每列每個變數的 SHAP 值, 基準值）。基準值加上各 SHAP 值等於預測值。"""
        values = self.model.predict(data[self.features].astype(float), pred_contrib=True)
        return pd.DataFrame(values[:, :-1], index=data.index, columns=self.features), float(values[0, -1])


def previous_average(data: pd.DataFrame, target: str) -> pd.Series:
    """最簡單的作法：用前一個交易日全市場的平均偏誤當預測。"""
    daily = data.groupby("trade_date")[target].mean().sort_index().shift()
    return data["trade_date"].map(daily)


def score(actual: np.ndarray, predicted: np.ndarray, benchmark: float) -> tuple[float, float]:
    """（樣本外 R², 平均絕對誤差）。R² 以訓練期平均為基準，比它差時是負值。"""
    error = actual - predicted
    return float(1 - (error @ error) / ((actual - benchmark) @ (actual - benchmark))), float(np.abs(error).mean())


def block_interval(
    days: np.ndarray, values: np.ndarray, *, block: int = 20, draws: int = 2000, level: float = 0.95, seed: int = 0
) -> tuple[float, float]:
    """平均數的信賴區間：以連續 block 個交易日為單位重抽，保留同一天與相鄰日期之間的相關。"""
    _, day = np.unique(days, return_inverse=True)
    total, count = np.bincount(day, values), np.bincount(day).astype(float)
    size = len(total)
    block = min(block, size)
    starts = np.random.default_rng(seed).integers(0, size, (draws, -(-size // block)))
    index = ((starts[:, :, None] + np.arange(block)) % size).reshape(draws, -1)[:, :size]
    means = total[index].sum(axis=1) / count[index].sum(axis=1)
    tail = (1 - level) / 2
    return float(np.quantile(means, tail)), float(np.quantile(means, 1 - tail))


@dataclass(frozen=True)
class Comparison:
    # 索引是模型名稱；欄位 out_of_sample_r2, mean_absolute_error
    scores: pd.DataFrame
    # 線性模型的絕對誤差減 LightGBM 的，大於 0 表示 LightGBM 較準
    gain: float
    gain_interval: tuple[float, float]
    boosted: Boosted
    observations: int


def compare(split: Split, features: Sequence[str], target: str = "deviation") -> Comparison:
    """在測試期比較三種模型。測試期只能在模型定案後用一次。"""
    history = pd.concat([split.train, split.validation])
    # LightGBM 用驗證期決定樹的數量；線性模型沒有要調整的設定，所以直接用兩段一起估計
    linear = Linear(features).fit(history, target)
    boosted = Boosted(features).fit(split.train, split.validation, target)
    naive = previous_average(pd.concat([history, split.test]), target)[split.test.index]
    actual, benchmark = split.test[target].to_numpy(float), float(history[target].mean())
    predictions = {
        "前一日平均": naive.to_numpy(float),
        "線性模型": linear.predict(split.test),
        "LightGBM": boosted.predict(split.test),
    }
    scores = pd.DataFrame(
        {name: score(actual, p, benchmark) for name, p in predictions.items()},
        index=["out_of_sample_r2", "mean_absolute_error"],
    ).T
    gain = np.abs(actual - predictions["線性模型"]) - np.abs(actual - predictions["LightGBM"])
    interval = block_interval(split.test["trade_date"].to_numpy(), gain)
    return Comparison(scores, float(gain.mean()), interval, boosted, len(actual))


def unseen_issuers(
    data: pd.DataFrame, features: Sequence[str], train_end, *, target: str = "deviation", folds: int = 5, seed: int = 0
) -> pd.DataFrame:
    """用其他公司較早的資料，預測沒看過的公司較晚的偏誤，確認模型不是記住個別債券。"""
    issuers = np.sort(data["stock_id"].unique())
    fold = pd.Series(np.random.default_rng(seed).permutation(len(issuers)) % folds, index=issuers)
    group = data["stock_id"].map(fold)
    early = data["trade_date"] <= train_end
    days = np.sort(data.loc[early, "trade_date"].unique())
    # 訓練期最後五分之一用來決定樹的數量
    cut = days[int(len(days) * 0.8)]
    actual, linear, boosted, benchmark = [], [], [], []
    for k in range(folds):
        train, test = data[early & (group != k)], data[~early & (group == k)]
        if test.empty:
            continue
        first, last = train[train["trade_date"] < cut], train[train["trade_date"] >= cut]
        actual.append(test[target].to_numpy(float))
        linear.append(Linear(features).fit(train, target).predict(test))
        boosted.append(Boosted(features).fit(first, last, target).predict(test))
        benchmark.append(np.full(len(test), train[target].mean()))
    y, base = np.concatenate(actual), np.concatenate(benchmark)
    rows = {"線性模型": np.concatenate(linear), "LightGBM": np.concatenate(boosted)}
    return pd.DataFrame(
        {name: score(y - base, p - base, 0.0) for name, p in rows.items()},
        index=["out_of_sample_r2", "mean_absolute_error"],
    ).T
