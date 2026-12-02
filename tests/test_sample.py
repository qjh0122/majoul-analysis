"""合成数据的内部一致性：这些计数喂给「统计」页，子集关系错了页面会自相矛盾。

真实数据里的关系是从 mjai 事件流推出来的，天然自洽；合成数据是直接编的，
所以必须自己守住同样的约束——否则 CI 的端到端跑得通，页面上的比例却是错的。
"""

from __future__ import annotations

from majoul.sample import generate


def _rows(n: int = 120):
    _, _, stats, _, _ = generate(n, seed=7)
    return stats


def test_subsets_never_exceed_their_denominator():
    for s in _rows():
        assert s["reach_agari"] <= s["agari"]
        assert s["reach_agari"] <= s["reach"]
        assert s["reach_agari"] + s["reach_houjuu"] + s["reach_ryukyoku"] <= s["reach"]
        assert s["reach_first"] + s["reach_chase"] == s["reach"]
        assert s["furo_agari"] <= s["furo_hands"]
        assert s["furo_houjuu"] <= s["furo_hands"]
        assert s["furo_agari"] + s["furo_houjuu"] + s["furo_ryukyoku"] <= s["furo_hands"]
        assert s["houjuu_to_reach"] + s["houjuu_to_furo"] <= s["houjuu"]
        assert s["ura_hit"] <= s["ura_win"]


def test_same_hand_counted_once():
    """「和牌时立直」与「立直后和牌」是同一批局，两个字段必须相等。"""
    for s in _rows():
        assert s["agari_reach"] == s["reach_agari"]
        assert s["houjuu_reach"] == s["reach_houjuu"]
        assert s["agari_furo"] == s["furo_agari"]
        assert s["houjuu_furo"] == s["furo_houjuu"]
        assert s["ura_win"] == s["reach_agari"]


def test_rates_land_in_a_plausible_range():
    """整份数据的比例要像真实牌谱，否则截图与「形状一致」的承诺不符。"""
    rows = _rows(240)
    reach = sum(s["reach"] for s in rows)
    assert reach > 0
    assert 0.35 <= sum(s["reach_agari"] for s in rows) / reach <= 0.65
    assert 0.06 <= sum(s["reach_houjuu"] for s in rows) / reach <= 0.22
    assert 0.15 <= sum(s["ura_hit"] for s in rows) / sum(s["ura_win"] for s in rows) <= 0.45
    agari = sum(s["agari"] for s in rows)
    assert 0.20 <= sum(s["reach_agari"] for s in rows) / agari <= 0.55


def test_reach_junme_matches_reach_count():
    """巡目是合计值，除以次数要落在 6–14 巡；写错量级会让「立直巡目 0.9」这种数上页面。"""
    rows = _rows()
    reach = sum(s["reach"] for s in rows)
    agari = sum(s["agari"] for s in rows)
    assert 6 <= sum(s["reach_junme_sum"] for s in rows) / reach <= 14
    assert 6 <= sum(s["agari_junme_sum"] for s in rows) / agari <= 16


def test_timestamps_and_dan_are_monotonic():
    """时间轴不能倒挂。

    段位是按时间顺序推进的，一旦同一晚被抽成「先 23 点、后 19 点」，排序后段位
    就会来回跳，段位图凭空多出一次掉段——曾经真的画出来过，还进了 README 截图。
    """
    from majoul.sample import DAN_LADDER

    paipu, *_ = generate(120, seed=11)
    assert len({r["uuid"] for r in paipu}) == len(paipu)
    ordered = sorted(paipu, key=lambda r: r["start_time"])
    times = [r["start_time"] for r in ordered]
    assert times == sorted(times)
    levels = [DAN_LADDER.index(r["dan"]) for r in ordered]
    assert levels == sorted(levels)

