"""dataset 层：CSV 读取、字段换算、占位行处理。"""

from __future__ import annotations

import csv
import json

import pytest

from majoul import dataset


def _write_csv(path, fields, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    return path


# ── 占位行 ──────────────────────────────────────────────────

def test_placeholder_row_is_dropped_but_real_kyoku_zero_is_kept(tmp_path):
    """junme=-1 是占位行；kyoku=0 是合法的东一局，不能拿它当标记。

    这条锁的是「占位用 kyoku=0 误删 252 条真实东一局」那个事故。
    """
    _write_csv(
        tmp_path / "mortal_decisions.csv",
        ["uuid", "kyoku", "honba", "junme", "tehai", "actual", "expected", "confidence", "shanten"],
        [
            # 真实的东一局（kyoku=0）第 5 巡
            {"uuid": "u1", "kyoku": 0, "honba": 0, "junme": 5, "tehai": "1m", "actual": "打 1m",
             "expected": "打 2m", "confidence": 0.9, "shanten": 1},
            # 零偏离局的占位行
            {"uuid": "u2", "kyoku": "", "honba": "", "junme": -1, "tehai": "", "actual": "",
             "expected": "", "confidence": "", "shanten": ""},
        ],
    )
    got = dataset.load_decisions(tmp_path)
    assert list(got) == ["u1"]
    assert got["u1"][0]["kyoku"] == 0
    assert got["u1"][0]["junme"] == 5


def test_missing_decisions_file_is_not_an_error(tmp_path):
    # 老用户不跑 decisions 命令也能用其它视图
    assert dataset.load_decisions(tmp_path) == {}


# ── 时间与数值换算 ──────────────────────────────────────────

@pytest.mark.parametrize(
    "raw,expected",
    [
        ("2026-01-02 03:04:05", "2026-01-02T03:04:05"),
        ("2026-01-02 03:04", "2026-01-02T03:04:00"),
        ("2026/01/02 03:04", "2026-01-02T03:04:00"),
    ],
)
def test_normalize_time_accepts_known_formats(raw, expected):
    assert dataset.normalize_time(raw) == expected


def test_normalize_time_rejects_garbage():
    assert dataset.normalize_time("昨天下午") is None
    assert dataset.normalize_time(None) is None


# ── 分片合并 ────────────────────────────────────────────────

def test_shard_results_override_main_table(tmp_path):
    """并发分片里的评分要覆盖主表同 uuid 的旧结果。"""
    base = {"uuid": "u1", "rating": "", "match_rate": ""}
    _write_csv(tmp_path / "mortal_results.csv", ["uuid", "rating", "match_rate"], [base])
    _write_csv(
        tmp_path / "mortal_results_w2.csv",
        ["uuid", "rating", "match_rate"],
        [{"uuid": "u1", "rating": "88.5", "match_rate": "0.77"}],
    )
    got = dataset.load_results(tmp_path)
    assert got["u1"]["rating"] == "88.5"


def test_rows_without_rating_do_not_enter_results(tmp_path):
    _write_csv(
        tmp_path / "mortal_results.csv",
        ["uuid", "rating", "match_rate"],
        [{"uuid": "u1", "rating": "", "match_rate": ""}],
    )
    assert dataset.load_results(tmp_path) == {}


# ── 对局装配 ────────────────────────────────────────────────

def test_score_delta_is_relative_to_25000(tmp_path):
    _write_csv(
        tmp_path / "paipu_list.csv",
        ["uuid", "start_time", "room", "rank", "score", "dan", "opp_dan", "paipu_url"],
        [{"uuid": "u1", "start_time": "2026-01-02 03:04:05", "room": "Jade", "rank": "1",
          "score": "42000", "dan": "St1", "opp_dan": "4.5", "paipu_url": "http://p/1"}],
    )
    got = dataset.load_games(tmp_path)
    assert len(got) == 1
    assert got[0]["scoreDelta"] == 17000
    assert got[0]["dan"] == "St1"
    assert got[0]["startTime"] == "2026-01-02T03:04:05"


def test_games_sorted_by_time_desc(tmp_path):
    _write_csv(
        tmp_path / "paipu_list.csv",
        ["uuid", "start_time", "room", "rank", "score", "dan", "opp_dan", "paipu_url"],
        [
            {"uuid": "old", "start_time": "2026-01-01 00:00:00", "room": "Jade", "rank": "1",
             "score": "30000", "dan": "Ms1", "opp_dan": "", "paipu_url": ""},
            {"uuid": "new", "start_time": "2026-02-01 00:00:00", "room": "Jade", "rank": "2",
             "score": "25000", "dan": "Ms2", "opp_dan": "", "paipu_url": ""},
        ],
    )
    got = dataset.load_games(tmp_path)
    assert [g["uuid"] for g in got] == ["new", "old"]


def test_empty_dan_becomes_none_not_empty_string(tmp_path):
    # 空字符串会让前端 `g.dan ? ... : ...` 判断走错分支
    _write_csv(
        tmp_path / "paipu_list.csv",
        ["uuid", "start_time", "room", "rank", "score", "dan", "opp_dan", "paipu_url"],
        [{"uuid": "u1", "start_time": "2026-01-01 00:00:00", "room": "Jade", "rank": "1",
          "score": "30000", "dan": "  ", "opp_dan": "", "paipu_url": ""}],
    )
    assert dataset.load_games(tmp_path)[0]["dan"] is None


# ── 载荷 ────────────────────────────────────────────────────

def test_build_payload_shape(game_factory):
    games = [
        game_factory(uuid="a", start="2026-01-02T00:00:00", rank=1, score_delta=8000),
        game_factory(uuid="b", start="2026-01-01T00:00:00", rank=2, score_delta=1000, rating=None),
    ]
    payload = dataset.build(games, "测试玩家", 12345)
    assert payload["player"] == {"name": "测试玩家", "sapkId": 12345}
    assert payload["stats"]["total"] == 2
    assert payload["stats"]["analyzed"] == 1
    assert payload["stats"]["firstGame"] == "2026-01-01T00:00:00"
    assert payload["stats"]["lastGame"] == "2026-01-02T00:00:00"
    # 只有前端算不出来的东西才进载荷；逐局汇总交给报表层实时算
    assert "insights" in payload
    json.dumps(payload)  # 必须可直接序列化


def test_source_hash_ignores_import_time(game_factory):
    games = [game_factory(uuid="a")]
    first = dataset.build(games, "p", 1)["sourceHash"]
    second = dataset.build(games, "p", 1)["sourceHash"]
    assert first == second


def test_build_changes_hash_when_data_changes(game_factory):
    a = dataset.build([game_factory(uuid="a", score_delta=0)], "p", 1)["sourceHash"]
    b = dataset.build([game_factory(uuid="a", score_delta=1000)], "p", 1)["sourceHash"]
    assert a != b


# ── 巡目统计与逐手截断 ──────────────────────────────────────

def _decisions_csv(tmp_path, count):
    fields = ["uuid", "kyoku", "honba", "junme", "tehai", "actual", "expected", "confidence", "shanten"]
    rows = [
        {"uuid": "u1", "kyoku": 0, "honba": 0, "junme": i + 1, "tehai": "1m", "actual": "打 1m",
         "expected": "打 2m", "confidence": str(0.5 + i * 0.05), "shanten": 1}
        for i in range(count)
    ]
    _write_csv(tmp_path / "mortal_decisions.csv", fields, rows)


def test_games_keep_only_three_decisions_but_csv_stays_full(tmp_path):
    """载荷里每局截 3 条（复盘看不完），CSV 是全量（巡目统计要分母）。"""
    _decisions_csv(tmp_path, 7)
    _write_csv(
        tmp_path / "paipu_list.csv",
        ["uuid", "start_time", "room", "rank", "score", "dan", "opp_dan", "paipu_url"],
        [{"uuid": "u1", "start_time": "2026-01-01 00:00:00", "room": "Jade", "rank": "1",
          "score": "30000", "dan": "Ms1", "opp_dan": "", "paipu_url": ""}],
    )
    got = dataset.load_games(tmp_path)[0]
    assert len(got["decisions"]) == 3
    # 截断取置信度最高的三条
    assert [d["confidence"] for d in got["decisions"]] == [0.8, 0.75, 0.7]
    # 但读取层没有丢数据
    assert len(dataset.load_decisions(tmp_path)["u1"]) == 7


def test_load_junme_parses_triples(tmp_path):
    _write_csv(
        tmp_path / "mortal_junme.csv",
        ["uuid", "junme", "decisions", "deviations"],
        [
            {"uuid": "u1", "junme": 2, "decisions": 13, "deviations": 6},
            {"uuid": "u1", "junme": 3, "decisions": 13, "deviations": 0},
        ],
    )
    assert dataset.load_junme(tmp_path) == {"u1": [[2, 13, 6], [3, 13, 0]]}


def test_load_junme_skips_rows_without_decisions(tmp_path):
    # 决策数为 0 的行会让前端除以零
    _write_csv(
        tmp_path / "mortal_junme.csv",
        ["uuid", "junme", "decisions", "deviations"],
        [{"uuid": "u1", "junme": 5, "decisions": 0, "deviations": 0}],
    )
    assert dataset.load_junme(tmp_path) == {}


def test_games_carry_junme_stats(tmp_path):
    _write_csv(
        tmp_path / "paipu_list.csv",
        ["uuid", "start_time", "room", "rank", "score", "dan", "opp_dan", "paipu_url"],
        [{"uuid": "u1", "start_time": "2026-01-01 00:00:00", "room": "Jade", "rank": "1",
          "score": "30000", "dan": "Ms1", "opp_dan": "", "paipu_url": ""}],
    )
    _write_csv(
        tmp_path / "mortal_junme.csv",
        ["uuid", "junme", "decisions", "deviations"],
        [{"uuid": "u1", "junme": 2, "decisions": 10, "deviations": 3}],
    )
    assert dataset.load_games(tmp_path)[0]["junme"] == [[2, 10, 3]]


def test_missing_junme_file_yields_empty_list(tmp_path):
    _write_csv(
        tmp_path / "paipu_list.csv",
        ["uuid", "start_time", "room", "rank", "score", "dan", "opp_dan", "paipu_url"],
        [{"uuid": "u1", "start_time": "2026-01-01 00:00:00", "room": "Jade", "rank": "1",
          "score": "30000", "dan": "Ms1", "opp_dan": "", "paipu_url": ""}],
    )
    assert dataset.load_games(tmp_path)[0]["junme"] == []


# ── 巡目统计与逐手截断 ──────────────────────────────────────

def _decisions_csv(tmp_path, count):
    fields = ["uuid", "kyoku", "honba", "junme", "tehai", "actual", "expected", "confidence", "shanten"]
    rows = [
        {"uuid": "u1", "kyoku": 0, "honba": 0, "junme": i + 1, "tehai": "1m", "actual": "打 1m",
         "expected": "打 2m", "confidence": str(0.5 + i * 0.05), "shanten": 1}
        for i in range(count)
    ]
    _write_csv(tmp_path / "mortal_decisions.csv", fields, rows)


def test_games_keep_only_three_decisions_but_csv_stays_full(tmp_path):
    """载荷里每局截 3 条（复盘看不完），CSV 是全量（巡目统计要分母）。"""
    _decisions_csv(tmp_path, 7)
    _write_csv(
        tmp_path / "paipu_list.csv",
        ["uuid", "start_time", "room", "rank", "score", "dan", "opp_dan", "paipu_url"],
        [{"uuid": "u1", "start_time": "2026-01-01 00:00:00", "room": "Jade", "rank": "1",
          "score": "30000", "dan": "Ms1", "opp_dan": "", "paipu_url": ""}],
    )
    got = dataset.load_games(tmp_path)[0]
    assert len(got["decisions"]) == 3
    # 截断取置信度最高的三条
    assert [d["confidence"] for d in got["decisions"]] == [0.8, 0.75, 0.7]
    # 但读取层没有丢数据
    assert len(dataset.load_decisions(tmp_path)["u1"]) == 7


def test_load_junme_parses_triples(tmp_path):
    _write_csv(
        tmp_path / "mortal_junme.csv",
        ["uuid", "junme", "decisions", "deviations"],
        [
            {"uuid": "u1", "junme": 2, "decisions": 13, "deviations": 6},
            {"uuid": "u1", "junme": 3, "decisions": 13, "deviations": 0},
        ],
    )
    assert dataset.load_junme(tmp_path) == {"u1": [[2, 13, 6], [3, 13, 0]]}


def test_load_junme_skips_rows_without_decisions(tmp_path):
    # 决策数为 0 的行会让前端除以零
    _write_csv(
        tmp_path / "mortal_junme.csv",
        ["uuid", "junme", "decisions", "deviations"],
        [{"uuid": "u1", "junme": 5, "decisions": 0, "deviations": 0}],
    )
    assert dataset.load_junme(tmp_path) == {}


def test_games_carry_junme_stats(tmp_path):
    _write_csv(
        tmp_path / "paipu_list.csv",
        ["uuid", "start_time", "room", "rank", "score", "dan", "opp_dan", "paipu_url"],
        [{"uuid": "u1", "start_time": "2026-01-01 00:00:00", "room": "Jade", "rank": "1",
          "score": "30000", "dan": "Ms1", "opp_dan": "", "paipu_url": ""}],
    )
    _write_csv(
        tmp_path / "mortal_junme.csv",
        ["uuid", "junme", "decisions", "deviations"],
        [{"uuid": "u1", "junme": 2, "decisions": 10, "deviations": 3}],
    )
    assert dataset.load_games(tmp_path)[0]["junme"] == [[2, 10, 3]]


def test_missing_junme_file_yields_empty_list(tmp_path):
    _write_csv(
        tmp_path / "paipu_list.csv",
        ["uuid", "start_time", "room", "rank", "score", "dan", "opp_dan", "paipu_url"],
        [{"uuid": "u1", "start_time": "2026-01-01 00:00:00", "room": "Jade", "rank": "1",
          "score": "30000", "dan": "Ms1", "opp_dan": "", "paipu_url": ""}],
    )
    assert dataset.load_games(tmp_path)[0]["junme"] == []


# ── 段位字段（前端按筛选重算依赖它们）────────────────────────

def _paipu(tmp_path, extra=None):
    row = {"uuid": "u1", "start_time": "2026-01-02 03:04:05", "room": "Jade", "rank": "1",
           "score": "42000", "dan": "St1", "opp_dan": "", "paipu_url": ""}
    row.update(extra or {})
    _write_csv(
        tmp_path / "paipu_list.csv",
        ["uuid", "start_time", "room", "rank", "score", "dan", "opp_dan", "paipu_url"],
        [row],
    )


def test_games_carry_pt_and_dan_bounds(tmp_path):
    _paipu(tmp_path)
    g = dataset.load_games(tmp_path)[0]
    # 圣1：起 2000 / 满 4000；Jade 一位 42000 → ceil(17+15+110)=142
    assert g["danStart"] == 2000
    assert g["danMax"] == 4000
    assert g["pt"] == 142


def test_games_without_dan_have_null_pt(tmp_path):
    _paipu(tmp_path, {"dan": ""})
    g = dataset.load_games(tmp_path)[0]
    assert g["pt"] is None and g["danStart"] is None and g["danMax"] is None


def test_build_attaches_dan_score_without_mutating_input(game_factory):
    games = [
        game_factory(uuid="a", dan="Ms1", start="2026-01-01T00:00:00", rank=1, score_delta=8000),
        game_factory(uuid="b", dan="Ms1", start="2026-01-02T00:00:00", rank=2, score_delta=1000),
    ]
    payload = dataset.build(games, "p", 1)
    by_uuid = {g["uuid"]: g for g in payload["games"]}
    assert by_uuid["a"]["danScore"] == 1533
    assert by_uuid["b"]["danScore"] == 1594
    # 入参不能被写脏：sourceHash 是对它序列化算出来的
    assert "danScore" not in games[0]


def test_rank_points_carry_constants(game_factory):
    payload = dataset.build([game_factory(dan="St1")], "p", 1)
    c = payload["rankPoints"]["constants"]
    assert c["rankDelta"] and c["modeDelta"]["Throne"] and c["levelNames"]


# ── 段位字段（前端按筛选重算依赖它们）────────────────────────

def _paipu(tmp_path, extra=None):
    row = {"uuid": "u1", "start_time": "2026-01-02 03:04:05", "room": "Jade", "rank": "1",
           "score": "42000", "dan": "St1", "opp_dan": "", "paipu_url": ""}
    row.update(extra or {})
    _write_csv(
        tmp_path / "paipu_list.csv",
        ["uuid", "start_time", "room", "rank", "score", "dan", "opp_dan", "paipu_url"],
        [row],
    )


def test_games_carry_pt_and_dan_bounds(tmp_path):
    _paipu(tmp_path)
    g = dataset.load_games(tmp_path)[0]
    # 圣1：起 2000 / 满 4000；Jade 一位 42000 → ceil(17+15+110)=142
    assert g["danStart"] == 2000
    assert g["danMax"] == 4000
    assert g["pt"] == 142


def test_games_without_dan_have_null_pt(tmp_path):
    _paipu(tmp_path, {"dan": ""})
    g = dataset.load_games(tmp_path)[0]
    assert g["pt"] is None and g["danStart"] is None and g["danMax"] is None


def test_build_attaches_dan_score_without_mutating_input(game_factory):
    games = [
        game_factory(uuid="a", dan="Ms1", start="2026-01-01T00:00:00", rank=1, score_delta=8000),
        game_factory(uuid="b", dan="Ms1", start="2026-01-02T00:00:00", rank=2, score_delta=1000),
    ]
    payload = dataset.build(games, "p", 1)
    by_uuid = {g["uuid"]: g for g in payload["games"]}
    assert by_uuid["a"]["danScore"] == 1533
    assert by_uuid["b"]["danScore"] == 1594
    # 入参不能被写脏：sourceHash 是对它序列化算出来的
    assert "danScore" not in games[0]


def test_rank_points_carry_constants(game_factory):
    payload = dataset.build([game_factory(dan="St1")], "p", 1)
    c = payload["rankPoints"]["constants"]
    assert c["rankDelta"] and c["modeDelta"]["Throne"] and c["levelNames"]
