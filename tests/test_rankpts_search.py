"""逐级搜索的安定段位：每级用该级罚分与主场房间，跨房间不沿用旧表。

闭式解只在豪/圣这段近似成立；一旦算出超过圣3，它给的数字（例如「圣127」）
没有意义。这里锁住搜索版的三个行为：正常求交、触顶给局数、样本不足不出数。
"""

from majoul import rankpts


def _games(counts, scores, room="Jade", dan="St1", dan_score=2000):
    """按顺位计数与各顺位平均终局点造对局；scoreDelta = 终局点 − 25000。"""
    games = []
    for rank, (n, avg) in enumerate(zip(counts, scores), start=1):
        for i in range(n):
            games.append({
                "rank": rank,
                "room": room,
                "scoreDelta": avg - 25000,
                "startTime": f"2026-01-{(len(games) % 28) + 1:02d}T00:00:00",
                "dan": dan,
                "danScore": dan_score,
            })
    return games


def test_expected_point_matches_hand_calculation():
    rates = [0.30, 0.25, 0.25, 0.20]
    avgs = [42308, 31820, 21450, 1575]

    # 杰2（金）：1位 ceil(17.308+15)+80=113；2位 ceil(6.82+5)+40=52；
    #            3位 ceil(-3.55-5)+0=-8；4位 ceil(-23.425-15)-100=-138（杰2 罚分 100）
    got = rankpts.expected_point(rates, avgs, 3, 2, "Gold")
    assert round(got, 6) == 17.3


def test_konten_uses_fixed_table_not_score():
    rates = [0.4, 0.3, 0.2, 0.1]
    rich = rankpts.expected_point(rates, [60000, 40000, 20000, 5000], 6, 1, "Throne")
    poor = rankpts.expected_point(rates, [30000, 25000, 20000, 15000], 6, 1, "Throne")

    assert rich == poor == 0.4 * 50 + 0.3 * 20 + 0.2 * -20 + 0.1 * -50


def test_penalty_grows_with_level_within_room():
    rates = [0.30, 0.25, 0.25, 0.20]
    avgs = [40000, 31000, 22000, 14000]
    st1 = rankpts.expected_point(rates, avgs, 5, 1, "Jade")
    st3 = rankpts.expected_point(rates, avgs, 5, 3, "Jade")

    assert st1 > st3  # 圣3 罚分更重，四位掉得更多


def test_search_finds_crossing_and_reports_label():
    games = _games([30, 25, 23, 22], [40000, 31000, 22000, 14000])

    out = rankpts.search_stable_level(games, "Jade")

    assert out["saturated"] is False
    assert out["label"].split("+")[0] in {"豪1", "豪2", "豪3", "圣1", "圣2", "圣3"}
    ladder = out["ladder"]
    assert ladder[-2]["expected"] > 0 >= ladder[-1]["expected"]  # 真的跨过零点


def test_strong_data_saturates_and_gives_games_to_konten():
    games = _games([60, 25, 10, 5], [45000, 32000, 20000, 8000])

    out = rankpts.search_stable_level(games, "Jade")

    assert out["saturated"] is True
    assert out["label"] == "魂+"
    assert out["drift"] > 0
    assert out["gamesToKonten"] and out["gamesToKonten"] > 0


def test_insufficient_games_returns_reason():
    games = _games([10, 8, 6, 4], [40000, 31000, 22000, 14000])

    out = rankpts.search_stable_level(games, "Jade")

    assert out["insufficient"] is True
    assert out["reason"] == "few"


def test_zero_fourth_rate_is_not_a_number():
    games = _games([30, 30, 40, 0], [40000, 31000, 22000, 14000])

    out = rankpts.search_stable_level(games, "Jade")

    assert out["insufficient"] is True
    assert out["reason"] == "noFourth"


def test_search_agrees_with_closed_form_on_jade():
    """玉之间上两套算法应当给出同一个段位——这是搜索版最有力的自检。"""
    games = _games([30, 25, 23, 22], [40000, 31000, 22000, 14000])

    search = rankpts.search_stable_level(games, "Jade")
    closed = rankpts.stable_level(games, "Jade")

    # 统一成「段位索引」再比：杰1=6 豪1=9 圣1=12
    idx = {"豪1": 9, "豪2": 10, "豪3": 11, "圣1": 12, "圣2": 13, "圣3": 14}
    base, frac = search["label"].split("+")
    search_idx = idx[base] + float(frac)

    value = float(closed["label"][1:])
    closed_idx = 12 + (value - 1) if closed["label"].startswith("圣") else 9 + (value - 1)

    # 闭式解不扣罚分、搜索版逐级扣，允许 0.3 个小段的差
    assert abs(search_idx - closed_idx) < 0.3


def test_search_starts_from_current_level_not_from_jie1():
    """圣1 的差数据不该被算成「杰2」。

    从杰1 起步时，四位率 30% 的顺位结构会在杰段找到零点（杰段罚分只有 80–120），
    于是给出「杰2」——数学上成立，但玩家不会去打杰之间，这个结论没有意义。
    搜索必须从当前段位出发，向下也只走到本房间下限。
    """
    games = _games([34, 18, 18, 30], [42308, 31820, 21450, 1575], dan="St1", dan_score=2000)

    out = rankpts.search_stable_level(games, "Jade")

    assert out["belowFloor"] is True
    assert out["label"] == "豪1-"
    # 梯子只在玉之间内，不出现杰段
    assert all(x["label"][0] in "豪圣魂" for x in out["ladder"])
    assert out["ladder"][0]["label"] == "圣1"


def test_jie_player_climbs_from_his_own_level():
    """杰2 的强数据从杰2 起步，一路跨到魂天；梯子第一项就是杰2。"""
    games = _games([12, 10, 10, 8], [42308, 31820, 21450, 1575], room="Gold", dan="Ex2", dan_score=791)

    out = rankpts.search_stable_level(games, "Gold", min_games=20)

    assert out["ladder"][0]["label"] == "杰2"
    assert out["saturated"] is True
    assert out["label"] == "魂+"
    assert out["gamesToKonten"] and out["gamesToKonten"] > 0
