"""三麻：常量表与逐级搜索的口径。

三麻与四麻共用 ``search_stable_agg``，但常量是另一套。这几条断言盯的是
「有没有把四麻的表套到三麻上」——那会让页面给出一个看起来合理、实际错位的段位。
"""

from __future__ import annotations

from majoul import rankpts


def test_three_player_tables_are_separate() -> None:
    """基准点、顺位档数、房间加算都必须是三麻自己那一套。"""
    cfg = rankpts.VARIANTS["3p"]
    assert cfg["seats"] == 3
    assert cfg["base"] == 35000
    assert cfg["rank"] == [15, 0, -15]
    # 三麻的加算只加一位，二位三位为 0
    assert cfg["mode"]["Gold"] == [105, 0, 0]
    assert cfg["konten"]["Throne"] == [50, 0, -50]
    # 四麻的表没被改动
    assert rankpts.VARIANTS["4p"]["base"] == 25000
    assert rankpts.VARIANTS["4p"]["mode"]["Gold"] == [80, 40, 0, 0]


def test_penalty_hits_third_place_in_three_player() -> None:
    """三麻没有四位，罚分必须扣在三位上。"""
    # 豪3：三麻罚分 215，四麻 195。同一组「全三位」的数据应当差 20 点。
    three = rankpts.expected_point_agg([0.0, 0.0, 1.0], [35000] * 3, 4, 3, "Jade", "3p")
    four = rankpts.expected_point_agg([0.0, 0.0, 0.0, 1.0], [25000] * 4, 4, 3, "Jade", "4p")
    assert three == -15 - 215
    assert four == -15 - 195


def test_search_starts_from_current_level() -> None:
    """起点是当前段位，不是杰1——三麻同样如此。"""
    rates = [0.39, 0.35, 0.26]
    avgs = [60638, 35095, 7103]
    out = rankpts.search_stable_agg(
        rates, avgs, start_major=3, start_minor=3, score=1837, room="Gold", variant="3p", games=115
    )
    assert out["ladder"][0]["label"] == "杰3"
    assert out["start"] == "杰3"
    assert out["games"] == 115
    # 三麻的输出不带 fourthRate，只带最后一位（三位）率
    assert "fourthRate" not in out
    assert out["lastRate"] == 26.0


def test_ladder_is_monotone_inside_a_room() -> None:
    """同一房间内，段位越高期望越低（罚分变重）。

    杰3 → 豪1 会从金之间换到玉之间，房间加算变大，期望可以反弹；
    这是「不折减」口径的直接后果，不是 bug。所以只在房间内部比单调。
    """
    rates = [0.39, 0.35, 0.26]
    avgs = [60638, 35095, 7103]
    out = rankpts.search_stable_agg(
        rates, avgs, start_major=3, start_minor=3, score=1837, room="Gold", variant="3p", games=115
    )
    ladder = out["ladder"]
    assert len(ladder) >= 4
    for room in ("Jade",):
        rows = [x for x in ladder if x["room"] == room]
        assert len(rows) >= 3
        assert all(a["expected"] > b["expected"] for a, b in zip(rows, rows[1:]))


def test_insufficient_sample_is_reported() -> None:
    """不足门槛时不编数字。三麻的门槛写在 three.py，这里只验证聚合入口的兜底。"""
    out = rankpts.search_stable_agg([0.7, 0.1], [65000, 31000], start_major=4, start_minor=1, room="Jade", variant="3p")
    assert out["insufficient"] is True


def test_crawl_routes_three_player_modes_to_ikeda() -> None:
    """三麻必须换域名：主站会把 21–26 重定向到四麻的 12。"""
    from majoul import crawl

    assert crawl.variant_of_mode("22") == "3p"
    assert crawl.variant_of_mode("9") == "4p"
    assert "ikeda.sapk.ch" in crawl.player_url("24", 1)
    assert "amae-koromo.sapk.ch" in crawl.player_url("12", 1)


def test_load_games_converts_three_player_scores(tmp_path) -> None:
    """逐局清单 → 与四麻同构的记录：基准点 35000，罚分扣三位。"""
    from majoul import three

    path = tmp_path / "paipu_list_3p.csv"
    path.write_text(
        "uuid,paipu_url,start_time,score,rank,room,dan,opp_dan\n"
        "u1,http://x/?paipu=u1_a1,2026-12-09 17:48:00,9600,3,Jade,Ms1,7.0\n"
        "u2,http://x/?paipu=u2_a1,2026-12-09 18:11:00,70200,1,Jade,Ms1,7.0\n",
        encoding="utf-8",
    )
    games = three.load_games(path)
    by_id = {g["uuid"]: g for g in games}

    assert by_id["u1"]["scoreDelta"] == 9600 - 35000
    # 实盘核对过：玉南三位 9600 分那一局就是 -205
    assert by_id["u1"]["pt"] == -205
    # 玉南一位 70200 分：ceil(35.2 + 15 + 160) = 211
    assert by_id["u2"]["pt"] == 211
    # 段内分从豪1 起分 1400 累加
    assert by_id["u1"]["danStart"] == 1400
    assert by_id["u1"]["danScore"] == 1400 - 205
    assert by_id["u2"]["danScore"] == 1400 - 205 + 211


def test_tail_alignment_lands_on_aggregate_score() -> None:
    """末端对齐：形状不变，末点精确等于牌谱屋的聚合值。

    用例是构造出来的：豪1 起跑 1400，四局走成 1200 / 1420 / 1900，聚合给 1800。
    """
    from majoul import three

    segments = [
        {
            "dan": "Ms1",
            "label": "豪1",
            "startPoint": 1400.0,
            "points": [1400.0, 1200.0, 1420.0, 1900.0],
            "endPoint": 1900.0,
            "games": 3,
        }
    ]
    drift = three._align_tail(segments, 1800)
    assert drift == -100
    assert segments[0]["points"][0] == 1400
    assert segments[0]["endPoint"] == 1800
    # 残差 -100 按 3 局匀摊，每局 -33.3
    assert segments[0]["points"] == [1400.0, 1166.7, 1353.3, 1800.0]


def test_tail_alignment_is_a_noop_when_already_aligned() -> None:
    from majoul import three

    segments = [{"points": [1400.0, 1800.0], "endPoint": 1800.0, "games": 1}]
    assert three._align_tail(segments, 1800) == 0.0
    assert segments[0]["points"] == [1400.0, 1800.0]


def test_level_of_handles_konten() -> None:
    from majoul import three

    lv = three.level_of(20601)
    assert lv["label"] == "魂1"
    assert lv["max"] == 2000
    assert three.level_of(20610)["label"] == "魂10"
    assert three._parts_from_label("魂1") == (6, 1)


def test_tail_alignment_updates_game_dan_scores() -> None:
    from majoul import three

    games = [
        {"uuid": "u3", "danScore": 1900.0},
        {"uuid": "u2", "danScore": 1420.0},
        {"uuid": "u1", "danScore": 1200.0},
    ]
    segments = [
        {
            "points": [1400.0, 1200.0, 1420.0, 1900.0],
            "_uuids": [None, "u1", "u2", "u3"],
            "endPoint": 1900.0,
            "games": 3,
        }
    ]
    three._align_tail(segments, 1800, games=games)
    by_id = {g["uuid"]: g["danScore"] for g in games}
    assert by_id == {"u1": 1166.7, "u2": 1353.3, "u3": 1800.0}


def test_pick_default_room_prefers_latest_south_room_over_historical_count() -> None:
    """升段后旧房间（Gold 117 局）历史总场次仍多于当前主场（Jade 116 局）时，应选最近在打的南场房间。"""
    from majoul import three

    rooms = {
        "Gold East": {"count": 9},
        "Gold": {"count": 117},
        "Jade": {"count": 116},
    }
    games = [
        {"room": "Gold East", "startTime": "2026-12-23 19:00:00"},
        {"room": "Jade", "startTime": "2026-12-23 18:15:00"},
        {"room": "Gold", "startTime": "2026-12-10 20:00:00"},
    ]
    assert three._pick_default_room(rooms, games) == "Jade"
    assert three._pick_default_room(rooms, []) == "Gold"
