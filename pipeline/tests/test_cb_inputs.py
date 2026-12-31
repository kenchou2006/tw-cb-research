"""門檻與題目在 benchmarks/input_standards.py。"""

import pytest

pytest.importorskip("numpy")

from benchmarks.input_standards import LIMITS, evaluate  # noqa: E402


@pytest.fixture(scope="module")
def result():
    return evaluate()


# 速度依機器而定，不放進自動測試
@pytest.mark.parametrize("standard", [k for k in LIMITS if k != "scenario_seconds"])
def test_standard(result, standard):
    assert result[standard] <= LIMITS[standard], result["mistake_details"]
