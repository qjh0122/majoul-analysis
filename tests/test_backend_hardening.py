"""后端 P0/P1 防丢数据与边界口径加固测试。"""

from __future__ import annotations

import json
import numpy as np

from majoul import crawl, dataset, rankpts, report, selfcheck


def test_load_junme_deduplicates_same_uuid_and_turn(tmp_path):
    (tmp_path / "mortal_junme.csv").write_text(
        "uuid,junme,decisions,deviations\n"
        "u1,1,10,2\n"
        "u1,1,10,2\n"
        "u1,2,8,1\n",
        encoding="utf-8",
    )
    got = dataset.load_junme(tmp_path)
    assert got == {"u1": [[1, 10, 2], [2, 8, 1]]}


def test_selfcheck_exact_60_games_finds_changepoint_at_30():
    series = np.array([70.0] * 30 + [85.0] * 30)
    cp = selfcheck.find_changepoint(series, min_window=30)
    assert cp["idx"] == 30
    assert cp["delta"] == 15.0


def test_selfcheck_zero_variance_both_sides_does_not_flag_collapse():
    before = np.array([80.0] * 35)
    after = np.array([80.0] * 35)
    res = selfcheck._variance_drop(before, after)
    assert res["var_ratio"] == 1.0
    assert res["p_value"] == 1.0


def test_rankpts_minor_validation_int_starting_point_and_no_last():
    assert rankpts.dan_parts("Ms0") is None
    assert rankpts.dan_parts("Ms4") is None
    assert rankpts.dan_parts("Ms2") == (4, 2)
    sp = rankpts.starting_point(4, 1)
    assert isinstance(sp, int) and sp == 1400

    res = rankpts.search_stable_agg(
        [0.6, 0.4, 0.0],
        [42000, 33000, 0],
        start_major=4,
        start_minor=1,
        room="Jade",
        variant="3p",
        games=50,
    )
    assert res["insufficient"] is True
    assert res["reason"] == "noFourth"


def test_report_escapes_closing_script_tag_in_inline_json(tmp_path):
    ds = tmp_path / "dataset.json"
    ds.write_text(json.dumps({"player": {"name": "a</script>b"}, "games": []}), encoding="utf-8")
    out = tmp_path / "report.html"
    report.build(ds, out)
    html = out.read_text(encoding="utf-8")
    assert "a<\\/script>b" in html
    assert "a</script>b" not in html


def test_crawl_atomic_save_and_missing_score_rank_not_zero(tmp_path):
    target = tmp_path / "paipu_list.csv"
    crawl.save_records(
        target,
        {"u1": {"uuid": "u1", "paipu_url": "https://x", "start_time": "2026-01-01T00:00:00", "score": "", "rank": "", "room": "Gold", "dan": "Ex1", "opp_dan": ""}},
    )
    assert target.exists()
    assert not target.with_suffix(".csv.tmp").exists()

    parsed = crawl.parse_row(
        {
            "link": "https://game.maj-soul.com/1/?paipu=abc-123_a1",
            "date": "2026/01/01 12:00",
            "rank": "",
            "room": "Gld S",
            "line": "[Ex1] TestUser",
            "players": [{"href": "https://game.maj-soul.com/1/?paipu=abc-123_a1", "text": "[Ex1] TestUser", "isTarget": True}],
        },
        "TestUser",
    )
    assert parsed is None
