"""Wilson interval, summary and stability (eval/stats.py)."""
import pytest

from eval.stats import margin_of_error, stability, summarise, wilson_interval


def test_wilson_known_value():
    # 32/40 = 80 %: Wilson 95 % interval is about [65.2 %, 89.5 %].
    lo, hi = wilson_interval(32, 40)
    assert lo == pytest.approx(0.6518, abs=1e-3)
    assert hi == pytest.approx(0.8950, abs=1e-3)
    assert margin_of_error(32, 40) == pytest.approx(0.12, abs=0.01)  # the "about +/- 12 points" in the brief


def test_wilson_edges():
    assert wilson_interval(0, 10)[0] == 0.0
    assert wilson_interval(10, 10)[1] == pytest.approx(1.0)
    assert wilson_interval(10, 10)[0] < 1.0  # never a zero-width interval at 100 %
    assert wilson_interval(0, 0) == (0.0, 1.0)
    with pytest.raises(ValueError):
        wilson_interval(5, 4)


def test_summarise_and_stability():
    s = summarise([True, True, False, True])
    assert (s["n"], s["passed"], s["rate"]) == (4, 3, 0.75)
    assert s["ci95"][0] < 0.75 < s["ci95"][1]
    assert stability([True, True, False]) == pytest.approx(2 / 3)
    assert stability([False] * 5) == 1.0
