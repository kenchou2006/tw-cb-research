"""訓練模型。先執行 make_data。

python -m price_model.train                     # 神經網路
python -m price_model.train --model boosting    # 改用梯度提升樹
python -m price_model.train --compare           # 三種都訓練並比較，存下神經網路
"""

from __future__ import annotations

import argparse
import time

import numpy as np

from .make_data import FOLDER, load_data
from .model import KINDS, PriceModel

MODEL_FILE = FOLDER / "model.joblib"


def main() -> None:
    parser = argparse.ArgumentParser(description="訓練直接預測理論價的模型")
    parser.add_argument("--model", choices=KINDS, default="network")
    parser.add_argument("--contracts", type=int, help="只用前幾份合約，看教材變少時誤差如何；會取代先前存的模型")
    parser.add_argument("--rounds", type=float, default=1.0, help="訓練量的倍數")
    parser.add_argument("--compare", action="store_true", help="三種模型都訓練並比較")
    args = parser.parse_args()
    data = load_data(FOLDER / "train.npz")
    rows, prices, groups = data["rows"], data["prices"], data["groups"]
    if args.contracts:
        keep = groups < args.contracts
        rows, prices, groups = rows[keep], prices[keep], groups[keep]
    for kind in KINDS if args.compare else [args.model]:
        started, used = time.perf_counter(), time.process_time()
        model = PriceModel(kind, rounds=args.rounds).fit(rows, prices, groups)
        # 用到多個核心時，核心秒數會比等待的時間長
        model.cpu_seconds = time.process_time() - used
        error = model.validation_error
        print(f"{KINDS[kind]}：沒看過的合約平均差 {error.mean():.3f} 元，99% 在 {np.quantile(error, 0.99):.2f} 元以內，"
              f"訓練 {time.perf_counter() - started:.0f} 秒", flush=True)  # fmt: skip
        if kind == (args.model if not args.compare else "network"):
            model.save(MODEL_FILE)
    print(f"已存到 {MODEL_FILE}")


if __name__ == "__main__":
    main()
