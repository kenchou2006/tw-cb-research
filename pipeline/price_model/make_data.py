"""產生教材：隨機的虛構合約，答案由三元樹計算。

python -m price_model.make_data                     # 約 10 到 15 分鐘（四核心）
python -m price_model.make_data --contracts 3000    # 先快速試一次，約 2 分鐘
"""

from __future__ import annotations

import argparse
import os
import time
from multiprocessing import Pool
from pathlib import Path

import numpy as np

from cb_pricing import price_curve

from .contracts import TRIGGER, sample_contract, to_bond
from .settings import CONTRACTS, LIMITS, TEST_CONTRACTS

FOLDER = Path(__file__).parent / "data"
TRAIN_SEED, TEST_SEED = 1, 2


def solve_contract(seed: tuple[int, int]) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """回傳（各列輸入, 理論價, 對轉換價值的敏感度, 計算秒數）。同一份合約的多個股價只需解一次。"""
    rows = sample_contract(np.random.default_rng(seed))
    started = time.process_time()
    # 已連續達標的天數只適用於高於門檻的股價，所以用最高的股價當代表
    bond, market = to_bond(rows[np.argmax(rows[:, 0])])
    values = price_curve(bond, market, list(rows[:, 0]))
    spent = time.process_time() - started
    return rows, np.array([v.price for v in values]), np.array([v.delta for v in values]), spent


def generate(contracts: int, seed: int, workers: int | None = None) -> dict[str, np.ndarray]:
    started = time.perf_counter()
    workers = workers or os.cpu_count() or 1
    parts = []
    with Pool(workers) as pool:
        for part in pool.imap(solve_contract, ((seed, i) for i in range(contracts)), chunksize=8):
            parts.append(part)
            if len(parts) % 1000 == 0:
                minutes = (time.perf_counter() - started) / len(parts) * (contracts - len(parts)) / 60
                print(f"已完成 {len(parts)}／{contracts} 份，約剩 {minutes:.1f} 分鐘", flush=True)
    rows, prices, deltas, seconds = zip(*parts, strict=True)
    return {
        "rows": np.concatenate(rows),
        "prices": np.concatenate(prices),
        "deltas": np.concatenate(deltas),
        # 第幾份合約；切分教材時，同一份合約不會同時出現在兩邊
        "groups": np.repeat(np.arange(contracts), [len(r) for r in rows]),
        "cpu_seconds": np.array(sum(seconds)),
        "limits": np.array(list(LIMITS.values())),
    }


def load_data(path: Path) -> dict[str, np.ndarray]:
    if not path.exists():
        raise SystemExit("還沒有教材，請先執行 python -m price_model.make_data")
    with np.load(path) as file:
        data = dict(file)
    if not np.array_equal(data["limits"], list(LIMITS.values())):
        raise SystemExit("settings.py 的範圍改過了，請重新執行 python -m price_model.make_data")
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description="用三元樹產生訓練與測試用的教材")
    parser.add_argument("--contracts", type=int, default=CONTRACTS, help="訓練用的合約份數")
    parser.add_argument("--test-contracts", type=int, default=TEST_CONTRACTS, help="測試用的合約份數")
    args = parser.parse_args()
    FOLDER.mkdir(exist_ok=True)
    for name, count, seed in (("train", args.contracts, TRAIN_SEED), ("test", args.test_contracts, TEST_SEED)):
        data = generate(count, seed)
        np.savez_compressed(FOLDER / f"{name}.npz", **data)
        above = (data["rows"][:, 0] >= TRIGGER).mean()
        print(f"{name}：{count} 份合約、{len(data['prices'])} 個理論價（{above:.0%} 高於贖回門檻），"
              f"計算共 {float(data['cpu_seconds']) / 60:.1f} 核心分鐘")  # fmt: skip


if __name__ == "__main__":
    main()
