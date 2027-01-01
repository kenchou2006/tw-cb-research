"""三種可以訓練的模型，介面相同。"""

from __future__ import annotations

import warnings
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import Ridge
from sklearn.neural_network import MLPRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import PolynomialFeatures, StandardScaler

from .contracts import COLUMNS, TRIGGER_DAYS
from .features import features
from .settings import LAYERS, LIMITS, SCHEDULE

KINDS = {"quadratic": "二次迴歸", "boosting": "梯度提升樹", "network": "神經網路"}
VALIDATION_SHARE = 0.1


class PriceModel:
    """rounds 是訓練量的倍數：0.5 表示只訓練一半，2 表示加倍。"""

    def __init__(self, kind: str = "network", *, rounds: float = 1.0, seed: int = 0):
        if kind not in KINDS:
            raise ValueError(f"模型種類必須是 {'、'.join(KINDS)}")
        self.kind, self.rounds, self.seed = kind, rounds, seed

    def fit(self, rows: np.ndarray, prices: np.ndarray, groups: np.ndarray) -> PriceModel:
        """留一成合約不拿來訓練，用來比較模型。訓練後 validation_error 是那些合約的誤差（元）。"""
        self.limits = dict(LIMITS)
        contracts = np.random.default_rng(self.seed).permutation(np.unique(groups))
        self.contracts = len(contracts)
        held_out = np.isin(groups, contracts[: max(1, int(len(contracts) * VALIDATION_SHARE))])
        inputs, hint = features(rows[~held_out])
        target = prices[~held_out] - hint
        self.scaler, self.unit = StandardScaler().fit(inputs), target.std()
        self.learner = self._train(self.scaler.transform(inputs), target / self.unit)
        self.validation_error = np.abs(self.predict(rows[held_out]) - prices[held_out])
        return self

    def _train(self, inputs: np.ndarray, target: np.ndarray):
        if self.kind == "quadratic":
            return make_pipeline(PolynomialFeatures(2), Ridge(1e-3)).fit(inputs, target)
        if self.kind == "boosting":
            return HistGradientBoostingRegressor(
                max_iter=max(1, round(1500 * self.rounds)), learning_rate=0.08, max_leaf_nodes=63,
                early_stopping=False, random_state=self.seed,
            ).fit(inputs, target)  # fmt: skip
        network = MLPRegressor(
            hidden_layer_sizes=LAYERS, alpha=1e-7, tol=0.0, n_iter_no_change=10**6, warm_start=True, random_state=self.seed
        )
        inputs, target = inputs.astype(np.float32), target.astype(np.float32)
        with warnings.catch_warnings():
            # 每一階段只訓練固定次數，所以一定會提醒「還沒收斂」
            warnings.simplefilter("ignore", ConvergenceWarning)
            for rate, passes, batch in SCHEDULE:
                network.set_params(
                    learning_rate_init=rate,
                    max_iter=max(1, round(passes * self.rounds)),
                    batch_size=min(batch, len(target)),
                )
                network.fit(inputs, target)
        return network

    def predict(self, rows: np.ndarray) -> np.ndarray:
        """理論價（元／面額 100 元）。輸入要在 settings.LIMITS 的範圍內，這裡不檢查。"""
        inputs, hint = features(rows)
        inputs = self.scaler.transform(inputs)
        if self.kind == "network":
            inputs = inputs.astype(np.float32)
        prices = hint + self.learner.predict(inputs).astype(float) * self.unit
        value, lock, days = (rows[:, COLUMNS.index(name)] for name in ("conversion_value", "lock", "days_met"))
        # 可以轉換時不會低於轉換價值；已滿 30 天、隨時會被贖回時就等於轉換價值
        prices = np.where(lock > 0, prices, np.maximum(prices, value))
        return np.where(days >= TRIGGER_DAYS, value, prices)

    def save(self, path: Path) -> None:
        joblib.dump(self, path)

    @staticmethod
    def load(path: Path) -> PriceModel:
        """只載入自己訓練的檔案；這種格式在載入時會執行檔案裡的內容。"""
        if not Path(path).exists():
            raise SystemExit("還沒有訓練好的模型，請先執行 python -m price_model.train")
        model = joblib.load(path)
        if model.limits != LIMITS:
            raise SystemExit("settings.py 的範圍改過了，請重新執行 make_data 與 train")
        return model
