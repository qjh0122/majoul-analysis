"""自查判定：门控与最小分段。

这套逻辑的价值全在「不该下结论的时候不下结论」，所以测试重点不是判得准，
而是样本不足时不许给出 AI 结论。
"""

from __future__ import annotations

import numpy as np
import pytest

from majoul import selfcheck


def _games(n: int, *, mr_lo=70.0, mr_hi=80.0, rating_lo=80.0, rating_hi=90.0, cut: int | None = None):
    """造一条按时间升序的对局序列；cut 之后用高值。"""
    out = []
    for i in range(n):
        high = cut is not None and i >= cut
        out.append(
            {
                "startTime": f"2026-01-{1 + i // 24:02d}T{i % 24:02d}:00:00",
                "matchRate": (mr_hi if high else mr_lo) + (i % 3) * 0.4,
                "rating": (rating_hi if high else rating_lo) + (i % 3) * 0.4,
                "rank": 1,
            }
        )
    return out


def test_too_few_games_returns_error_not_verdict():
    got = selfcheck.analyze(_games(40))
    assert "error" in got
    assert "grade" not in got


def test_need_is_twice_the_min_segment():
    need = max(selfcheck.DEFAULT_MIN_WINDOW, selfcheck.MIN_VERDICT_SEGMENT) * 2
    got = selfcheck.analyze(_games(need - 1))
    assert "error" in got
    assert str(need) in got["error"]


def test_short_tail_never_produces_high_confidence_verdict(monkeypatch):
    """尾段只有 9 局时，方差维度必须标记为样本不足，不能给出「极高置信」。

    锁的是「240 局自查判成极高概率 AI 辅助」那次——真正被判定的是最后 9 局。
    """
    games = _games(240, cut=231)  # 尾段 9 局
    monkeypatch.setattr(
        selfcheck,
        "find_changepoint",
        lambda *a, **k: {"idx": 231, "delta": 6.0, "p": 0.001, "t": 4.0, "cohenD": 1.2},
    )
    got = selfcheck.analyze(games)
    assert got["n"] == 240
    assert got["changepoint"]["nAfter"] == 9
    assert got["dims"]["dim3"].get("insufficient") is True
    assert "极高" not in got["grade"]


def test_variance_dimension_is_computed_when_both_sides_are_long_enough(monkeypatch):
    games = _games(240, cut=120)
    monkeypatch.setattr(
        selfcheck,
        "find_changepoint",
        lambda *a, **k: {"idx": 120, "delta": 10.0, "p": 0.001, "t": 4.0, "cohenD": 1.2},
    )
    got = selfcheck.analyze(games)
    assert got["dims"]["dim3"].get("insufficient") is not True
    assert got["changepoint"]["nBefore"] == 120
    assert got["changepoint"]["nAfter"] == 120


def test_gate_blocks_ai_verdict_when_variance_did_not_drop():
    """方差没缩小就别谈 AI：这是整套逻辑的门控项。"""
    grade, _ = selfcheck._verdict(combined_p=0.0001, var_dim={"p_value": 0.9, "var_ratio": 1.0}, delta_mr=2.0)
    assert "AI" not in grade
    assert grade.startswith("✓")


def test_gate_flags_unclear_change_when_jump_is_large():
    grade, _ = selfcheck._verdict(combined_p=0.0001, var_dim={"p_value": 0.9, "var_ratio": 1.0}, delta_mr=9.0)
    assert "性质不明" in grade


def test_insufficient_variance_dim_is_not_treated_as_dropped():
    # insufficient 的维度不能被当成「波动塌缩了」，否则样本不足反而更容易判 AI
    grade, _ = selfcheck._verdict(
        combined_p=0.0001, var_dim={"insufficient": True, "p_value": 0.001, "var_ratio": 5.0}, delta_mr=2.0
    )
    assert "AI" not in grade


def test_gate_pass_then_combined_p_grades_the_verdict():
    """分级看合并 p，不看 1 − p：p = 0.15 是「不显著」，不是「85% 置信」。"""
    dropped = {"p_value": 0.001, "var_ratio": 2.0, "insufficient": False}
    assert "极高" in selfcheck._verdict(0.0005, dropped, 5.0)[0]
    assert "高度" in selfcheck._verdict(0.005, dropped, 5.0)[0]
    assert "轻微" in selfcheck._verdict(0.03, dropped, 5.0)[0]
    # 门控通过但整体不显著：不许说「疑似」
    unsure = selfcheck._verdict(0.15, dropped, 5.0)[0]
    assert "疑似" not in unsure and "置信" not in unsure
    assert "不显著" in selfcheck._verdict(0.15, dropped, 5.0)[1]


def test_fisher_returns_p_not_one_minus_p():
    """单维度 p=0.016 配三个接近 1 的维度，合并后不该被读成高置信。"""
    chi2, p = selfcheck._fisher([0.0163, 0.311, 0.529, 0.928])
    assert 0.10 < p < 0.20
    assert chi2 > 10


def test_bh_corrects_single_signal_among_four():
    """4 个维度里只有一个 p=0.016，BH 校正后它不再显著——0/4 成立。"""
    q = selfcheck._bh([0.0163, 0.311, 0.529, 0.928])
    assert all(v > 0.05 for v in q)
    # 真的有两个强信号时，校正后仍然显著
    q2 = selfcheck._bh([0.001, 0.004, 0.4, 0.9])
    assert sum(1 for v in q2 if v < 0.05) == 2


def test_fulltime_requires_all_three_thresholds():
    games = _games(120, mr_lo=90.0, mr_hi=90.0, rating_lo=95.0, rating_hi=95.0)
    got = selfcheck.analyze(games)
    assert got["fulltime"]["is_fulltime"] is True
    assert "全程" in got["grade"]


def test_changepoint_detector_finds_upward_jump():
    series = np.concatenate([np.full(60, 70.0), np.full(60, 85.0)])
    cp = selfcheck.find_changepoint(series, min_window=8)
    assert 50 <= cp["idx"] <= 70
    assert cp["delta"] > 10


def test_changepoint_detector_ignores_flat_series():
    cp = selfcheck.find_changepoint(np.full(80, 75.0), min_window=8)
    assert cp["idx"] == -1 or cp["p"] > 0.05


@pytest.mark.parametrize("n", [0, 1, 15])
def test_changepoint_needs_two_windows(n):
    assert selfcheck.find_changepoint(np.full(n, 75.0), min_window=8)["idx"] == -1
