"""選擇用哪一個公式計算理論價。value_bonds.py、run_study.py 與 compare_formulas.py 共用。

主要公式是 Tsiveriotis–Fernandes，程式裡以 None 表示；第二個公式是 Ayache–Forsyth–Vetzal 違約模型，只用來對照。
"""

from __future__ import annotations

import argparse

from cb_pricing import DefaultModel

# 這兩個名稱會存進 core.model_run.parameters，改了就找不到先前的結果
MAIN = "Tsiveriotis-Fernandes"
SECOND = "Ayache-Forsyth-Vetzal"
# 暫定值，不是研究結論：沿用 cb_pricing/README.md 的例子，要和指導老師決定
PROVISIONAL = DefaultModel(recovery=0.4, stock_drop=0.3)


def add_settings(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--recovery", type=float, help=f"第二個公式：違約時拿回面額的比例。暫定 {PROVISIONAL.recovery}，要和指導老師決定")
    parser.add_argument("--stock-drop", type=float, help=f"第二個公式：違約時股價下跌的比例。暫定 {PROVISIONAL.stock_drop}，要和指導老師決定")


def add_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--model", choices=("tf", "ayache"), default="tf", help="理論價公式：tf 是主要公式，ayache 是對照用的第二個公式；結果分開存"
    )
    add_settings(parser)


def second(parser: argparse.ArgumentParser, options: argparse.Namespace) -> DefaultModel:
    """第二個公式的設定；沒有指定的用暫定值。"""
    recovery = PROVISIONAL.recovery if options.recovery is None else options.recovery
    stock_drop = PROVISIONAL.stock_drop if options.stock_drop is None else options.stock_drop
    try:
        return DefaultModel(recovery, stock_drop)
    except ValueError as error:
        parser.error(str(error))


def chosen(parser: argparse.ArgumentParser, options: argparse.Namespace) -> DefaultModel | None:
    if options.model == "ayache":
        return second(parser, options)
    if options.recovery is not None or options.stock_drop is not None:
        parser.error("--recovery 與 --stock-drop 只用於 --model ayache")
    return None


def parameters(model: DefaultModel | None) -> dict:
    """記在 core.model_run.parameters 的內容。"""
    if model is None:
        return {"model": MAIN}
    return {"model": SECOND, "recovery": model.recovery, "stock_drop": model.stock_drop}


def arguments(model: DefaultModel | None) -> str:
    """要算出同一組結果時，指令要加的選項。"""
    return f" --model ayache --recovery {model.recovery} --stock-drop {model.stock_drop}" if model else ""
