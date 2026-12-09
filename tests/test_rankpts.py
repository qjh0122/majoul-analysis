"""段位点与段位分的口径测试。

这些断言锁的是「已经被验证过的正确行为」，不是「实现长什么样」：
牌谱屋公式、切段依据、安定段位的房间限制，改动都必须让这里先红。
"""

from __future__ import annotations

import pytest

from majoul import rankpts


# ── 段位代码解析 ────────────────────────────────────────────

def test_dan_parts_maps_four_majors():
    assert rankpts.dan_parts("Cl1") == (2, 1)
    assert rankpts.dan_parts("Ex3") == (3, 3)
    assert rankpts.dan_parts("Ms1") == (4, 1)
    assert rankpts.dan_parts("St2") == (5, 2)


def test_dan_parts_rejects_unknown_major():
    # 曾经把雀豪猜成「Ma」，实际牌谱屋用的是 Ms，导致段位覆盖率只有 58%
    assert rankpts.dan_parts("Ma1") is None
    assert rankpts.dan_parts("") is None
    assert rankpts.dan_parts("St") is None
    assert rankpts.dan_parts("StX") is None


def test_dan_label_is_chinese():
    assert rankpts.dan_label("St1") == "圣1"
    assert rankpts.dan_label("Ms3") == "豪3"
    # 解析失败时原样返回，不要吞成「未知」把真实代码丢掉
    assert rankpts.dan_label("Ma1") == "Ma1"


# ── 单局 pt ─────────────────────────────────────────────────

def test_delta_point_jade_first_place():
    # ceil(0/1000 + 15 + 110) = 125
    got = rankpts.delta_point({"room": "Jade", "rank": 1, "scoreDelta": 0}, 4, 1)
    assert got == 125


def test_east_room_has_its_own_delta():
    """东风战是单独一档加算，不是南场的值。

    漏掉 East 键会让 delta_point 把东场局当「房间不在表内」直接返回 0，
    段位曲线就在打了东场的那几局原地不动——看起来像曲线算错了。
    """
    # 四麻金东一位：ceil(0 + 15 + 40) = 55；金南同位是 95
    assert rankpts.delta_point({"room": "Gold East", "rank": 1, "scoreDelta": 0}, 3, 1) == 55
    assert rankpts.delta_point({"room": "Gold", "rank": 1, "scoreDelta": 0}, 3, 1) == 95
    # 三麻三金东一位：ceil(0 + 15 + 55) = 70；三金南同位是 120
    assert rankpts.delta_point({"room": "Gold East", "rank": 1, "scoreDelta": 0}, 3, 1, variant="3p") == 70
    assert rankpts.delta_point({"room": "Gold", "rank": 1, "scoreDelta": 0}, 3, 1, variant="3p") == 120


def test_delta_point_fourth_place_subtracts_penalty():
    # ceil(-10 - 15 + 0) = -25，再减圣1 的罚分 210
    got = rankpts.delta_point({"room": "Jade", "rank": 4, "scoreDelta": -10000}, 5, 1)
    assert got == -25 - 210


def test_delta_point_penalty_can_be_disabled():
    got = rankpts.delta_point(
        {"room": "Jade", "rank": 4, "scoreDelta": -10000}, 5, 1, include_penalty=False
    )
    assert got == -25


def test_delta_point_unknown_room_or_rank_is_zero():
    assert rankpts.delta_point({"room": "Bronze", "rank": 1, "scoreDelta": 0}, 4, 1) == 0
    assert rankpts.delta_point({"room": "Jade", "rank": 5, "scoreDelta": 0}, 4, 1) == 0
    assert rankpts.delta_point({"room": "Jade", "rank": 1, "scoreDelta": None}, 4, 1) == 0


def test_delta_point_rounds_up_not_toward_zero():
    # 牌谱屋用 ceil：-8.5 应该变 -8，不是 -9
    got = rankpts.delta_point({"room": "Jade", "rank": 3, "scoreDelta": -3500}, 4, 1)
    assert got == -8


# ── 阶梯边界 ────────────────────────────────────────────────

def test_level_scale_boundaries():
    assert rankpts.max_point(4, 1) == 2800
    assert rankpts.max_point(4, 2) == 3200
    assert rankpts.starting_point(4, 1) == 1400
    # 魂天没有升段线概念，固定 2000
    assert rankpts.max_point(6, 1) == 2000
    assert rankpts.penalty_point(6, 1) == 0
    # 初心者从 0 起算，不是 max/2
    assert rankpts.starting_point(1, 1) == 0


# ── 切段 ────────────────────────────────────────────────────

def test_build_segments_splits_on_dan_change(game_factory):
    games = [
        game_factory(dan="Ms1", start="2026-01-01T00:00:00"),
        game_factory(dan="Ms1", start="2026-01-02T00:00:00"),
        game_factory(dan="Ms2", start="2026-01-03T00:00:00"),
    ]
    segs = rankpts.build_segments(games)
    assert [s["dan"] for s in segs] == ["Ms1", "Ms2"]
    assert segs[0]["games"] == 2
    assert segs[0]["startPoint"] == 1400
    assert segs[0]["maxPoint"] == 2800
    assert len(segs[0]["points"]) == 3  # 起点 + 两局


def test_build_segments_does_not_split_on_room_change(game_factory):
    # 圣1 里串一局王座不该被拆成两段，否则「距升段还差多少」会被碎片段算错
    games = [
        game_factory(dan="St1", room="Jade", start="2026-01-01T00:00:00"),
        game_factory(dan="St1", room="Throne", start="2026-01-02T00:00:00"),
        game_factory(dan="St1", room="Jade", start="2026-01-03T00:00:00"),
    ]
    segs = rankpts.build_segments(games)
    assert len(segs) == 1
    assert segs[0]["games"] == 3
    assert segs[0]["rooms"] == {"Jade": 2, "Throne": 1}


def test_build_segments_skips_games_without_dan(game_factory):
    games = [
        game_factory(dan="Ms1", start="2026-01-01T00:00:00"),
        game_factory(dan=None, start="2026-01-02T00:00:00"),
        game_factory(dan="Ms1", start="2026-01-03T00:00:00"),
    ]
    segs = rankpts.build_segments(games)
    assert len(segs) == 1
    assert segs[0]["games"] == 2  # 缺 dan 的局在轨迹上留缺口，但不切段


def test_build_segments_sorts_by_time(game_factory):
    games = [
        game_factory(dan="Ms2", start="2026-01-03T00:00:00"),
        game_factory(dan="Ms1", start="2026-01-01T00:00:00"),
        game_factory(dan="Ms1", start="2026-01-02T00:00:00"),
    ]
    segs = rankpts.build_segments(games)
    assert [s["dan"] for s in segs] == ["Ms1", "Ms2"]


def test_build_segments_empty_input():
    assert rankpts.build_segments([]) == []


# ── 安定段位 ────────────────────────────────────────────────

def _stable_games(game_factory, *, n_first: int, n_fourth: int, first_delta: int, fourth_delta: int):
    games = []
    for i in range(n_first):
        games.append(game_factory(rank=1, score_delta=first_delta, start=f"2026-01-01T00:{i % 60:02d}:00"))
    for i in range(n_fourth):
        games.append(game_factory(rank=4, score_delta=fourth_delta, start=f"2026-01-02T00:{i % 60:02d}:00"))
    return games


def test_stable_level_refuses_rooms_without_closed_form(game_factory):
    # 金之间的罚分表不同，牌谱屋会回退到逐步搜索；套闭式解会给出错口径的数字
    games = _stable_games(game_factory, n_first=50, n_fourth=50, first_delta=8000, fourth_delta=-6000)
    assert rankpts.stable_level(games, "Gold") is None
    assert rankpts.stable_level(games, None) is None


def test_stable_level_needs_100_games(game_factory):
    games = _stable_games(game_factory, n_first=50, n_fourth=49, first_delta=8000, fourth_delta=-6000)
    assert rankpts.stable_level(games, "Jade") is None


def test_stable_level_returns_none_without_fourth_place(game_factory):
    games = _stable_games(game_factory, n_first=100, n_fourth=0, first_delta=8000, fourth_delta=-6000)
    assert rankpts.stable_level(games, "Jade") is None


def test_stable_level_matches_closed_form(game_factory):
    """锁定公式：result = expected / (四位率 × 15) − 10。

    曾经这里用的是自编的 −(165 + 15x)，算出来比真实值低一大截。
    """
    # 75 局一位 + 25 局四位，凑出 25% 的四位率
    games = []
    for i in range(75):
        games.append(game_factory(rank=1, score_delta=8000, start=f"2026-01-01T00:{i:02d}:00"))
    for i in range(25):
        games.append(game_factory(rank=4, score_delta=-6000, start=f"2026-01-02T00:{i:02d}:00"))

    got = rankpts.stable_level(games, "Jade")
    assert got is not None
    # 一位 ceil(8+15+110) = 133，四位 ceil(-6-15) = -21。
    # 没有样本的顺位填 BASE_POINT（25000），components 只是占位，rates 为 0 不进期望。
    assert got["components"] == [133, 60, -5, -21]
    expected = 0.75 * 133 + 0.25 * (-21)
    assert got["expectedPoint"] == pytest.approx(expected, abs=1e-3)
    assert got["level"] == pytest.approx(expected / (0.25 * 15) - 10, abs=1e-4)
    assert got["fourthRate"] == 25.0


def test_stable_level_label_switches_to_saint_above_four(game_factory):
    games = []
    for i in range(96):
        games.append(game_factory(rank=1, score_delta=8000, start=f"2026-01-01T00:{i % 60:02d}:00"))
    for i in range(4):
        games.append(game_factory(rank=4, score_delta=-6000, start=f"2026-01-02T00:{i:02d}:00"))

    got = rankpts.stable_level(games, "Jade")
    assert got is not None
    assert got["level"] > 4
    # formatStableLevel2：level >= 4 显示为「圣(level − 3)」
    assert got["label"].startswith("圣")
    assert got["label"] == f"圣{got['level'] - 3:.2f}"


# ── build ───────────────────────────────────────────────────

def test_build_picks_main_room_and_latest_dan(game_factory):
    games = [
        game_factory(dan="Ms1", room="Gold", start="2026-01-01T00:00:00"),
        game_factory(dan="St1", room="Jade", start="2026-01-02T00:00:00"),
        game_factory(dan="St1", room="Jade", start="2026-01-03T00:00:00"),
    ]
    payload = rankpts.build(games)
    assert payload["mainRoom"] == "Jade"
    assert payload["latestDan"] == "St1"
    assert payload["latestDanLabel"] == "圣1"


def test_build_returns_none_without_dan():
    assert rankpts.build([{"room": "Jade", "rank": 1}]) is None


# ── 段内分（前端按筛选重算用）────────────────────────────────

def test_game_scores_returns_score_after_each_game(game_factory):
    games = [
        game_factory(dan="Ms1", uuid="a", rank=1, score_delta=8000, start="2026-01-01T00:00:00"),
        game_factory(dan="Ms1", uuid="b", rank=2, score_delta=1000, start="2026-01-02T00:00:00"),
    ]
    scores = rankpts.game_scores(games)
    # Ms1 起点 1400；一位 Jade ceil(8+15+110)=133，二位 ceil(1+5+55)=61
    assert scores["a"] == 1400 + 133
    assert scores["b"] == 1400 + 133 + 61


def test_game_scores_does_not_mutate_input(game_factory):
    """入参被写脏会让 dataset 的 sourceHash 随调用次数变化。"""
    import json

    games = [game_factory(dan="Ms1", uuid="a")]
    before = json.dumps(games, sort_keys=True)
    rankpts.game_scores(games)
    assert json.dumps(games, sort_keys=True) == before


def test_game_scores_is_repeatable(game_factory):
    games = [game_factory(dan="Ms1", uuid="a")]
    assert rankpts.game_scores(games) == rankpts.game_scores(games)


def test_game_scores_skips_games_without_dan(game_factory):
    games = [
        game_factory(dan="Ms1", uuid="a", start="2026-01-01T00:00:00"),
        game_factory(dan=None, uuid="b", start="2026-01-02T00:00:00"),
    ]
    assert set(rankpts.game_scores(games)) == {"a"}


def test_constants_are_exported_for_frontend():
    c = rankpts.constants()
    assert c["rankDelta"] == rankpts.RANK_DELTA
    assert c["modeDelta"]["Jade"] == rankpts.MODE_DELTA["Jade"]
    assert c["maxPoints"] == rankpts.MAX_POINTS
    assert c["penalty"] == rankpts.PENALTY


# ── 掉段：分数回到新段起点，不回退成负数 ──────────────────────

def test_demotion_starts_at_previous_level_starting_point(game_factory):
    """圣1 掉回豪3 时，牌谱屋 getAdjustedLevel 把分数重置为豪3 的起点（3600/2）。

    这条口径决定了段位图在掉段处的写法：断口不是「延续」，而是「回到新段起点」，
    所以图上必须另标 ▼，否则断口看起来和升段一模一样。
    """
    games = [
        game_factory(dan="St1", uuid="a", start="2026-01-01T00:00:00"),
        game_factory(dan="St1", uuid="b", start="2026-01-02T00:00:00"),
        game_factory(dan="Ms3", uuid="c", start="2026-01-03T00:00:00"),
    ]
    segs = rankpts.build_segments(games)
    assert [s["label"] for s in segs] == ["圣1", "豪3"]
    assert segs[1]["startPoint"] == 1800  # 豪3 满点 3600 → 起点 1800
    assert segs[1]["points"][0] == 1800


def test_minor_demotion_within_same_major(game_factory):
    """圣2 → 圣1 是掉小段：分数回到圣1 的起点（4000/2），不是原来的位置。"""
    games = [
        game_factory(dan="St2", uuid="a", start="2026-01-01T00:00:00"),
        game_factory(dan="St1", uuid="b", start="2026-01-02T00:00:00"),
    ]
    segs = rankpts.build_segments(games)
    assert [s["label"] for s in segs] == ["圣2", "圣1"]
    assert segs[1]["startPoint"] == 2000


def test_demotion_does_not_inherit_previous_score(game_factory):
    """掉段的那一刻不继承上一段的分数：新段从起点重新开始，所以图上必须是断口。

    如果改成「接着上一段往下画」，圣1 的 3800 会直接搬到豪3 的坐标系里，
    图上会变成一条掉到段外的线——这也是当初不在掉段处连线的原因。
    """
    games = [
        game_factory(dan="St1", uuid="a", start="2026-01-01T00:00:00"),
        game_factory(dan="St1", uuid="b", start="2026-01-02T00:00:00"),
        game_factory(dan="Ms3", uuid="c", start="2026-01-03T00:00:00"),
    ]
    segs = rankpts.build_segments(games)
    assert segs[1]["points"][0] == segs[1]["startPoint"]
    assert segs[1]["points"][0] != segs[0]["points"][-1]

