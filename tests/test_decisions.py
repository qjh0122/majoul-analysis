"""逐手偏离与巡目统计的抽取口径测试。"""

from __future__ import annotations

from majoul import decisions


def _entry(*, is_equal=False, actor=1, junme=3, prob=0.9, actual=None, expected=None, tehai=None):
    return {
        "is_equal": is_equal,
        "last_actor": actor,
        "junme": junme,
        "shanten": 2,
        "details": [{"prob": prob, "action": {"type": "dahai", "pai": "2p"}}],
        "actual": actual or {"type": "dahai", "pai": "4p"},
        "expected": expected or {"type": "dahai", "pai": "2p"},
        "state": {"tehai": tehai or ["1m", "2m"]},
    }


def _doc(*entries, seat=1):
    return {"player_id": seat, "review": {"kyokus": [{"kyoku": 0, "honba": 0, "entries": list(entries)}]}}


def _deviations(doc):
    return decisions.derive(doc)["deviations"]


def _junme(doc):
    return {row[0]: (row[1], row[2]) for row in decisions.derive(doc)["junme"]}


# ── 偏离 ────────────────────────────────────────────────────

def test_derive_keeps_only_deviations_including_opponent_discard_calls():
    """review.entries 全部属于本人决策：last_actor != seat 是他家打牌触发的鸣牌判断，必须保留。"""
    doc = _doc(
        _entry(is_equal=False, actor=1),
        _entry(is_equal=True, actor=1),
        _entry(
            is_equal=False,
            actor=0,  # 他家打牌触发的碰牌决策，同样是本人决策
            actual={"type": "none"},
            expected={"type": "pon", "pai": "5p"},
        ),
    )
    devs = _deviations(doc)
    assert len(devs) == 2
    assert devs[1]["kind"] == "furo"


def test_derive_shifts_junme_to_one_based():
    # Mortal 的 junme 从 0 起，直接展示会写成「第 0 巡」
    assert _deviations(_doc(_entry(junme=3)))[0]["junme"] == 4


def test_derive_keeps_all_deviations_not_just_top_three():
    """抓取阶段不再截断。

    曾经每局只留 confidence 最高的 3 条，导致巡目分布变成按置信度采样的偏样。
    截断现在放在 dataset 层（进载荷的仍是 3 条），抽取阶段必须是全量。
    """
    entries = [_entry(junme=i, prob=p) for i, p in enumerate([0.5, 0.95, 0.7, 0.9, 0.6])]
    assert len(_deviations(_doc(*entries))) == 5


def test_derive_skips_entry_without_details():
    # details 为空时不能取 details[0]，否则 IndexError 会把整局丢掉
    broken = _entry()
    broken["details"] = []
    assert _deviations(_doc(broken)) == []


def test_derive_returns_empty_when_all_equal():
    assert _deviations(_doc(_entry(is_equal=True))) == []


def test_derive_writes_one_based_honba_and_kyoku():
    doc = {
        "player_id": 1,
        "review": {"kyokus": [{"kyoku": 4, "honba": 2, "entries": [_entry()]}]},
    }
    out = _deviations(doc)
    assert out[0]["kyoku"] == 4
    assert out[0]["honba"] == 2


# ── 巡目统计 ────────────────────────────────────────────────

def test_junme_denominator_counts_equal_decisions():
    """分母是决策数，含未偏离的。只用偏离数当分母会算出恒等于 100% 的「率」。"""
    doc = _doc(
        _entry(junme=0, is_equal=True),
        _entry(junme=0, is_equal=True),
        _entry(junme=0, is_equal=False),
    )
    assert _junme(doc) == {1: (3, 1)}


def test_junme_groups_by_turn_and_sorts():
    doc = _doc(
        _entry(junme=2, is_equal=False),
        _entry(junme=0, is_equal=True),
        _entry(junme=0, is_equal=False),
    )
    assert decisions.derive(doc)["junme"] == [[1, 2, 1], [3, 1, 1]]


def test_junme_counts_call_decisions_from_other_last_actor():
    """他家打牌触发的鸣牌判断（last_actor != seat）同样计入本人巡目分母。"""
    doc = _doc(_entry(actor=0, junme=0), _entry(actor=1, junme=0, is_equal=True))
    assert _junme(doc) == {1: (2, 1)}


def test_junme_drops_entry_without_details_from_denominator():
    """算不出置信度的决策既不算偏离、也不算决策——否则偏离率被系统性压低。"""
    broken = _entry(junme=0, is_equal=False)
    broken["details"] = []
    doc = _doc(broken, _entry(junme=0, is_equal=True))
    assert _junme(doc) == {1: (1, 0)}


def test_zero_deviation_game_still_writes_junme_stats():
    """零偏离局的巡目统计同样是有效分母，不能因为没偏离就整局跳过。"""
    doc = _doc(_entry(junme=0, is_equal=True), _entry(junme=1, is_equal=True))
    got = decisions.derive(doc)
    assert got["deviations"] == []
    assert got["junme"] == [[1, 1, 0], [2, 1, 0]]


# ── 文案 ────────────────────────────────────────────────────

def test_action_text_marks_tsumogiri():
    assert decisions.action_text({"type": "dahai", "pai": "2p", "tsumogiri": True}) == "打 2p（摸切）"
    assert decisions.action_text({"type": "dahai", "pai": "2p"}) == "打 2p"


def test_action_text_covers_common_kinds():
    assert decisions.action_text({"type": "reach"}) == "立直"
    assert decisions.action_text({"type": "none"}) == "过"
    assert decisions.action_text({"type": "pon", "pai": "5m"}) == "碰 5m"
    # 未知类型原样带出，不要吞成空串
    assert decisions.action_text({"type": "dora"}) == "dora"


def test_placeholder_row_uses_negative_junme():
    """零偏离局的占位行必须是 junme=-1。

    曾经用 kyoku=0 当「已处理」标记，结果把所有真实的东一局一起删了。
    """
    row = {field: "" for field in decisions.FIELDS} | {"uuid": "u1", "junme": -1}
    assert row["junme"] == -1


# ── Q 值损失与四维分类 ───────────────────────────────────────

def test_derive_computes_q_loss():
    entry = {
        "is_equal": False,
        "last_actor": 1,
        "junme": 4,
        "shanten": 1,
        "details": [
            {"prob": 0.85, "q_value": 0.42, "action": {"type": "dahai", "pai": "2p"}},
            {"prob": 0.10, "q_value": -0.18, "action": {"type": "dahai", "pai": "4p"}},
        ],
        "actual": {"type": "dahai", "pai": "4p"},
        "expected": {"type": "dahai", "pai": "2p"},
        "state": {"tehai": ["1m", "2m", "4p", "2p"]},
    }
    got = decisions.derive(_doc(entry))
    assert got["deviations"][0]["q_loss"] == 0.6
    assert got["deviations"][0]["kind"] == "heqie"


def test_derive_classifies_four_skill_kinds_and_aggregates():
    # mjai_log 中他家（actor=2）在东1局第 2 巡（0-based junme=1）立直成立
    doc = {
        "player_id": 1,
        "mjai_log": [
            {"type": "start_kyoku", "kyoku": 1, "honba": 0},
            {"type": "tsumo", "actor": 1, "pai": "1m"},
            {"type": "dahai", "actor": 1, "pai": "9m"},
            {"type": "tsumo", "actor": 2, "pai": "2m"},
            {"type": "reach", "actor": 2},
            {"type": "dahai", "actor": 2, "pai": "8p"},
            {"type": "reach_accepted", "actor": 2},
            {"type": "end_kyoku"},
        ],
        "review": {
            "kyokus": [{
                "kyoku": 0,
                "honba": 0,
                "entries": [
                    # 1. heqie（第 0 巡，他家未立直，普通打牌，一致）
                    {
                        "is_equal": True, "last_actor": 1, "junme": 0, "shanten": 2,
                        "details": [{"prob": 0.9, "q_value": 0.1, "action": {"type": "dahai", "pai": "9m"}}],
                        "actual": {"type": "dahai", "pai": "9m"},
                        "expected": {"type": "dahai", "pai": "9m"},
                        "state": {"tehai": ["1m", "9m"]},
                    },
                    # 2. furo（他家打牌触发的副露判断：last_actor=0 != seat=1，碰 vs 过，偏离）
                    {
                        "is_equal": False, "last_actor": 0, "junme": 0, "shanten": 1,
                        "details": [
                            {"prob": 0.8, "q_value": 0.3, "action": {"type": "pon", "pai": "5p"}},
                            {"prob": 0.2, "q_value": 0.05, "action": {"type": "none"}},
                        ],
                        "actual": {"type": "none"},
                        "expected": {"type": "pon", "pai": "5p"},
                        "state": {"tehai": ["5p", "5p"]},
                    },
                    # 3. riichi（立直判断：立直 vs 默听，偏离）
                    {
                        "is_equal": False, "last_actor": 1, "junme": 0, "shanten": 0,
                        "details": [
                            {"prob": 0.9, "q_value": 0.5, "action": {"type": "reach"}},
                            {"prob": 0.1, "q_value": 0.1, "action": {"type": "dahai", "pai": "3s"}},
                        ],
                        "actual": {"type": "dahai", "pai": "3s"},
                        "expected": {"type": "reach"},
                        "state": {"tehai": ["3s"]},
                    },
                    # 4. defense（第 2 巡，他家已在第 1 巡立直成立，打牌防守，偏离）
                    {
                        "is_equal": False, "last_actor": 1, "junme": 2, "shanten": 2,
                        "details": [
                            {"prob": 0.95, "q_value": -0.1, "action": {"type": "dahai", "pai": "E"}},
                            {"prob": 0.05, "q_value": -0.8, "action": {"type": "dahai", "pai": "5m"}},
                        ],
                        "actual": {"type": "dahai", "pai": "5m"},
                        "expected": {"type": "dahai", "pai": "E"},
                        "state": {"tehai": ["E", "5m"]},
                    },
                ],
            }]
        },
    }
    got = decisions.derive(doc)
    kinds = [d["kind"] for d in got["deviations"]]
    assert kinds == ["furo", "riichi", "defense"]
    skills = {row[0]: tuple(row[1:]) for row in got["skills"]}
    assert skills["heqie"] == (1, 1, 0.0, 0, 0, 0)
    assert skills["furo"] == (1, 0, 0.25, 1, 0, 1)
    assert skills["riichi"] == (1, 0, 0.4, 1, 0, 1)
    assert skills["defense"] == (1, 0, 0.7, 1, 0, 0)


def test_done_uuids_invalidates_old_schema(tmp_path):
    dec_path = tmp_path / "mortal_decisions.csv"
    # 旧表头（缺少 q_loss / kind / 场况字段）应返回空集合触发全量刷新
    dec_path.write_text("uuid,kyoku,honba,junme,shanten,confidence,actual,expected,tehai\nu1,0,0,1,1,0.9,打 1m,打 2m,1m 2m\n", encoding="utf-8")
    assert decisions.done_uuids(dec_path) == set()

    # 新表头包含完整字段时正常返回已完成 uuid
    dec_path.write_text(",".join(decisions.FIELDS) + "\nu1,0,0,1,1m 2m,打 1m,打 2m,0.9,0.2,heqie,1,9m,E,2,26000,0\n", encoding="utf-8")
    assert decisions.done_uuids(dec_path) == {"u1"}


def test_derive_extracts_kyoku_context_dora_wind_rank_score_and_opp_riichi():
    doc = {
        "player_id": 2,
        "mjai_log": [
            {
                "type": "start_kyoku",
                "kyoku": 1,
                "honba": 0,
                "oya": 1,
                "dora_marker": "9m",
                "scores": [31000, 26000, 22000, 21000],
            },
            {"type": "tsumo", "actor": 2, "pai": "1m"},
            {"type": "dahai", "actor": 2, "pai": "9s"},
            {"type": "dora", "dora_marker": "5p"},
            {"type": "reach_accepted", "actor": 0},
            {"type": "tsumo", "actor": 2, "pai": "2m"},
            {"type": "reach_accepted", "actor": 3},
            {"type": "end_kyoku"},
        ],
        "review": {
            "kyokus": [{
                "kyoku": 0,
                "honba": 0,
                "entries": [
                    {
                        "is_equal": False, "last_actor": 2, "junme": 0, "shanten": 2,
                        "details": [
                            {"prob": 0.9, "q_value": 0.2, "action": {"type": "dahai", "pai": "1m"}},
                            {"prob": 0.1, "q_value": 0.0, "action": {"type": "dahai", "pai": "9s"}},
                        ],
                        "actual": {"type": "dahai", "pai": "9s"},
                        "expected": {"type": "dahai", "pai": "1m"},
                        "state": {"tehai": ["1m", "9s"]},
                    },
                    {
                        "is_equal": False, "last_actor": 2, "junme": 2, "shanten": 1,
                        "details": [
                            {"prob": 0.9, "q_value": 0.1, "action": {"type": "dahai", "pai": "E"}},
                            {"prob": 0.1, "q_value": -0.3, "action": {"type": "dahai", "pai": "5m"}},
                        ],
                        "actual": {"type": "dahai", "pai": "5m"},
                        "expected": {"type": "dahai", "pai": "E"},
                        "state": {"tehai": ["E", "5m"]},
                    },
                ],
            }]
        },
    }
    devs = decisions.derive(doc)["deviations"]
    assert len(devs) == 2
    # 第 0 巡：仅初始宝牌指示 9m，0 家立直；seat=2, oya=1 → 南家，22000 排 3 位
    assert devs[0]["dora"] == "9m"
    assert devs[0]["jikaze"] == "S"
    assert devs[0]["kyoku_rank"] == 3
    assert devs[0]["kyoku_score"] == 22000
    assert devs[0]["opp_riichi"] == 0
    # 第 2 巡：杠宝牌 5p 已翻出，actor 0 与 actor 3 两家已立直
    assert devs[1]["dora"] == "9m 5p"
    assert devs[1]["opp_riichi"] == 2


def test_write_merged_preserves_expired_rows_and_noop_when_empty(tmp_path):
    """refresh 安全合并：成功重取的 uuid 覆盖旧行，404 未取回的旧行保留；fresh 为空时不改原文件。"""
    p = tmp_path / "mortal_decisions.csv"
    old_a = {f: "" for f in decisions.FIELDS} | {"uuid": "u-expired", "kyoku": "0", "junme": "3", "actual": "打 1m"}
    old_b = {f: "" for f in decisions.FIELDS} | {"uuid": "u-live", "kyoku": "1", "junme": "5", "actual": "打 2p"}
    decisions.append_rows(p, decisions.FIELDS, [old_a, old_b])
    before_bytes = p.read_bytes()

    # fresh 为空时必须原样不动
    decisions._write_merged(p, decisions.FIELDS, [old_a, old_b], [])
    assert p.read_bytes() == before_bytes

    # 仅 u-live 重取成功，u-expired 模拟 404 未取回 → 两者都保留且 u-live 更新为新行
    new_b = {f: "" for f in decisions.FIELDS} | {"uuid": "u-live", "kyoku": "1", "junme": "5", "actual": "打 3p", "dora": "9m"}
    decisions._write_merged(p, decisions.FIELDS, [old_a, old_b], [new_b])
    rows = {r["uuid"]: r for r in decisions.read_csv(p)}
    assert set(rows) == {"u-expired", "u-live"}
    assert rows["u-expired"]["actual"] == "打 1m"
    assert rows["u-live"]["actual"] == "打 3p"
    assert rows["u-live"]["dora"] == "9m"


def test_derive_encodes_fuuros_candidates_tiles_left_furiten_and_skill_bias():
    entry_furo_over = {
        "is_equal": False,
        "last_actor": 0,
        "junme": 7,
        "shanten": 0,
        "tiles_left": 12,
        "at_furiten": True,
        "details": [
            {"prob": 0.742, "q_value": 0.35, "action": {"type": "none"}},
            {"prob": 0.185, "q_value": 0.24, "action": {"type": "pon", "pai": "P", "consumed": ["P", "P"]}},
            {"prob": 0.073, "q_value": 0.10, "action": {"type": "daiminkan", "pai": "P", "consumed": ["P", "P", "P"]}},
        ],
        "actual": {"type": "pon", "pai": "P", "consumed": ["P", "P"]},
        "expected": {"type": "none"},
        "state": {
            "tehai": ["2m", "3m", "4m", "6p"],
            "fuuros": [
                {"type": "chi", "target": 0, "pai": "6m", "consumed": ["5mr", "7m"]},
                {"type": "ankan", "consumed": ["W", "W", "W", "W"]},
                {"type": "kakan", "pai": "P", "previous_pon_pai": "P", "consumed": ["P", "P"]},
            ],
        },
    }
    entry_riichi_over = {
        "is_equal": False,
        "last_actor": 1,
        "junme": 9,
        "shanten": 0,
        "tiles_left": 28,
        "at_furiten": False,
        "details": [
            {"prob": 0.80, "q_value": 0.40, "action": {"type": "dahai", "pai": "6p"}},
            {"prob": 0.20, "q_value": 0.15, "action": {"type": "reach"}},
        ],
        "actual": {"type": "reach"},
        "expected": {"type": "dahai", "pai": "6p"},
        "state": {"tehai": ["6p", "7p"], "fuuros": []},
    }
    got = decisions.derive(_doc(entry_furo_over, entry_riichi_over))
    d0, d1 = got["deviations"]
    assert d0["fuuros"] == "chi:*6m,5mr,7m;ankan:W,W,W,W;kakan:*P,*P,P,P"
    assert d0["tiles_left"] == 12
    assert d0["furiten"] == 1
    assert d0["candidates"] == "过|74.2|0.000;碰 P|18.5|-0.110;大明杠 P|7.3|-0.250"
    assert d1["furiten"] == 0
    assert d1["tiles_left"] == 28

    skills = {row[0]: tuple(row[1:]) for row in got["skills"]}
    # entry_furo_over: q_loss = 0.35 - 0.24 = 0.11 (< 0.15 → blunders=0), actual=pon vs expected=none → over_act=1
    assert skills["furo"] == (1, 0, 0.11, 0, 1, 0)
    # entry_riichi_over: q_loss = 0.40 - 0.15 = 0.25 (>= 0.15 → blunders=1), actual=reach vs expected=dahai → over_act=1
    assert skills["riichi"] == (1, 0, 0.25, 1, 1, 0)
