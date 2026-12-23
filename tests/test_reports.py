"""牌效率指标（reports.derive）的口径测试。

这层的每个数字都会直接出现在「牌效率」卡片上，算错不会被任何人发现——
比如副露率按次数算会得到 55.5% 这种大于 100% 的值。
"""

from __future__ import annotations

from majoul import reports


def _log(*events):
    return {"player_id": 0, "mjai_log": list(events)}


def test_furo_rate_counts_hands_not_calls():
    """副露率按「有鸣牌的局」算，不按次数。

    同一局碰两次再吃一次，次数是 3，但只能算 1 局副露；用次数当分子会出现
    超过 100% 的「率」。
    """
    doc = _log(
        {"type": "start_kyoku"},
        {"type": "pon", "actor": 0, "pai": "5m"},
        {"type": "pon", "actor": 0, "pai": "5p"},
        {"type": "chi", "actor": 0, "pai": "3s"},
        {"type": "hora", "actor": 0, "target": 0, "deltas": [8000, -3000, -3000, -2000]},
    )
    got = reports.derive(doc)
    assert got["kyokus"] == 1
    assert got["furo"] == 3      # 次数，仅供展示
    assert got["furo_hands"] == 1  # 局数，副露率的分母口径


def test_ankan_is_not_furo():
    # 暗杠手牌仍是门清，混进副露会把门清打法误判成副露打法
    doc = _log(
        {"type": "start_kyoku"},
        {"type": "ankan", "actor": 0, "pai": "5m"},
        {"type": "kakan", "actor": 0, "pai": "5p"},
    )
    got = reports.derive(doc)
    assert got["furo"] == 1  # 加杠算副露
    assert got["furo_hands"] == 1


def test_other_players_calls_do_not_count():
    doc = _log(
        {"type": "start_kyoku"},
        {"type": "pon", "actor": 2, "pai": "5m"},
        {"type": "reach_accepted", "actor": 3},
    )
    got = reports.derive(doc)
    assert got["furo"] == 0
    assert got["furo_hands"] == 0
    assert got["reach"] == 0


def test_reach_stick_is_deducted_before_settlement():
    """立直棒先离手，结算时并入和了者的 deltas。

    不先扣 1000 的话，四家分数加起来不是 100000，最终顺位会算错。
    """
    doc = _log(
        {"type": "start_kyoku"},
        {"type": "reach_accepted", "actor": 0},
        {"type": "hora", "actor": 1, "target": 1, "deltas": [-1000, 8000, -3000, -3000]},
    )
    got = reports.derive(doc)
    assert got["reach"] == 1
    # 25000 - 1000 - 1000 = 23000
    assert got["final_score"] == 23000
    # 四家合计必须是 100000，否则说明立直棒或 deltas 有一边没处理
    assert got["final_score"] + 33000 + 22000 + 22000 == 100000


def test_tsumo_and_deal_in_points_are_separated():
    doc = _log(
        {"type": "start_kyoku"},
        {"type": "hora", "actor": 0, "target": 0, "deltas": [8000, -3000, -3000, -2000]},
        {"type": "hora", "actor": 2, "target": 0, "deltas": [-5200, 0, 5200, 0]},
    )
    got = reports.derive(doc)
    assert got["agari"] == 1
    assert got["tsumo"] == 1
    assert got["houjuu"] == 1
    assert got["agari_points"] == 8000
    assert got["houjuu_points"] == -5200


def test_deal_in_is_not_counted_as_agari():
    doc = _log(
        {"type": "start_kyoku"},
        {"type": "hora", "actor": 1, "target": 0, "deltas": [-3900, 3900, 0, 0]},
    )
    got = reports.derive(doc)
    assert got["agari"] == 0
    assert got["houjuu"] == 1


def test_ryukyoku_counts():
    doc = _log(
        {"type": "start_kyoku"},
        {"type": "ryukyoku", "deltas": [-1000, -1000, -1000, 3000]},
    )
    got = reports.derive(doc)
    assert got["ryukyoku"] == 1


def test_derive_rejects_bad_seat_or_empty_log():
    assert reports.derive({"player_id": 4, "mjai_log": [{"type": "start_kyoku"}]}) is None
    assert reports.derive({"player_id": 0, "mjai_log": []}) is None


def test_derive_returns_none_without_kyoku():
    assert reports.derive(_log({"type": "reach_accepted", "actor": 0})) is None


def test_report_json_url_extracts_static_path():
    url = "https://mjai.ekyu.moe/killerducky/?data=/report/2026/x.json"
    assert reports.report_json_url(url) == "https://mjai.ekyu.moe/report/2026/x.json"
    assert reports.report_json_url("") is None
    assert reports.report_json_url("https://mjai.ekyu.moe/killerducky/") is None


# ── A 档细分指标（按小局状态机）──────────────────────────────

def test_reach_first_vs_chase_judged_before_adding_self():
    """本人立直时场上已有人立直才算追立；判断必须早于把自己写进集合。"""
    doc = _log(
        {"type": "start_kyoku"},
        {"type": "tsumo", "actor": 0},
        {"type": "reach_accepted", "actor": 0},   # 本人先制
        {"type": "end_kyoku"},
        {"type": "start_kyoku"},
        {"type": "reach_accepted", "actor": 1},   # 别人先立
        {"type": "tsumo", "actor": 0},
        {"type": "reach_accepted", "actor": 0},   # 本人追立
        {"type": "end_kyoku"},
    )
    got = reports.derive(doc)
    assert got["reach_first"] == 1
    assert got["reach_chase"] == 1
    assert got["reach"] == 2


def test_chased_counts_only_after_self_reach():
    doc = _log(
        {"type": "start_kyoku"},
        {"type": "reach_accepted", "actor": 0},
        {"type": "reach_accepted", "actor": 2},
        {"type": "reach_accepted", "actor": 3},
        {"type": "end_kyoku"},
    )
    got = reports.derive(doc)
    assert got["reach_chased"] == 1
    assert got["reach_chase"] == 0


def test_self_draw_is_actor_equals_target():
    """自摸的判据是 actor == target，不是 target 缺席。"""
    doc = _log(
        {"type": "start_kyoku"},
        {"type": "tsumo", "actor": 0},
        {"type": "tsumo", "actor": 1},
        {"type": "hora", "actor": 1, "target": 1, "deltas": [-9000, 12000, -2000, -1000]},
        {"type": "end_kyoku"},
    )
    got = reports.derive(doc)
    assert got["bombed"] == 1       # 本人被自摸失点 9000
    assert got["bombed_pts"] == 9000
    assert got["houjuu"] == 0       # 自摸不算本人放铳


def test_reach_junme_counted_once_at_end_kyoku():
    """立直流局后又有人 ron 的情况下，巡目不能重复计入。"""
    doc = _log(
        {"type": "start_kyoku"},
        {"type": "tsumo", "actor": 0},
        {"type": "tsumo", "actor": 1},
        {"type": "tsumo", "actor": 2},
        {"type": "tsumo", "actor": 3},
        {"type": "reach_accepted", "actor": 0},
        {"type": "ryukyoku", "deltas": [0, 0, 0, 0]},
        {"type": "hora", "actor": 1, "target": 2, "deltas": [0, 1000, -1000, 0]},
        {"type": "end_kyoku"},
    )
    got = reports.derive(doc)
    assert got["reach_ryukyoku"] == 1
    assert got["reach_junme_sum"] == 1   # 本人只摸了 1 次（第 1 巡立直），只加一次


def test_furo_outcomes_and_houjuu_to_who():
    doc = _log(
        {"type": "start_kyoku"},
        {"type": "pon", "actor": 0},
        {"type": "reach_accepted", "actor": 2},
        {"type": "hora", "actor": 2, "target": 0, "deltas": [0, 0, 8000, -8000]},
    )
    got = reports.derive(doc)
    assert got["furo_houjuu"] == 1
    assert got["houjuu_furo"] == 1       # 本人放铳时已副露
    assert got["houjuu_to_reach"] == 1   # 放铳至立直家
    assert got["houjuu_reach"] == 0      # 本人没立直


def test_max_honba_and_detail_fields_always_present():
    doc = _log(
        {"type": "start_kyoku", "honba": 2},
        {"type": "end_kyoku"},
        {"type": "start_kyoku", "honba": 5},
    )
    got = reports.derive(doc)
    assert got["max_honba"] == 5
    assert all(k in got for k in reports.DETAIL_FIELDS)


def test_detail_state_does_not_leak_across_kyoku():
    """上一局的副露不能带到下一局。"""
    doc = _log(
        {"type": "start_kyoku"},
        {"type": "pon", "actor": 0},
        {"type": "hora", "actor": 1, "target": 1, "deltas": [-1000, 3000, -1000, -1000]},
        {"type": "end_kyoku"},
        {"type": "start_kyoku"},
        {"type": "hora", "actor": 0, "target": 0, "deltas": [8000, -3000, -3000, -2000]},
    )
    got = reports.derive(doc)
    assert got["furo_agari"] == 0
    assert got["agari_furo"] == 0
    assert got["agari_reach"] == 0


def test_junme_counts_own_draws_only():
    """巡目是本人摸牌次数，四家都数会得到 4 倍。"""
    doc = _log(
        {"type": "start_kyoku"},
        {"type": "tsumo", "actor": 1},
        {"type": "tsumo", "actor": 2},
        {"type": "tsumo", "actor": 3},
        {"type": "tsumo", "actor": 0},
        {"type": "hora", "actor": 0, "target": 0, "deltas": [8000, -3000, -3000, -2000]},
    )
    got = reports.derive(doc)
    assert got["agari_junme_sum"] == 1


# ── 里宝率 ──────────────────────────────────────────────────

def test_dora_from_marker_cycles_correctly():
    # 数牌 9 回到 1；风牌与三元牌各自循环，不能混成同一环
    assert reports.dora_from_marker("1m") == "2m"
    assert reports.dora_from_marker("9m") == "1m"
    assert reports.dora_from_marker("9p") == "1p"
    assert reports.dora_from_marker("E") == "S"
    assert reports.dora_from_marker("N") == "E"
    assert reports.dora_from_marker("P") == "F"   # 白 → 发
    assert reports.dora_from_marker("C") == "P"   # 中 → 白


def test_red_five_counts_as_plain_five():
    # 赤五与普通五对里宝是同一张，不区分
    assert reports.base_tile("5pr") == "5p"
    assert reports.base_tile("5s") == "5s"


def _ura_doc(*, self_reach, ura, tehai, ron_pai=None):
    """构造一局：本人和牌，可选荣和与立直。"""
    end = {"type": "hora", "actor": 0, "target": 0 if ron_pai is None else 1,
           "deltas": [8000, -3000, -3000, -2000], "ura_markers": ura}
    log = [{"type": "start_kyoku"}]
    if self_reach:
        log.append({"type": "reach_accepted", "actor": 0})
    if ron_pai is not None:
        log.append({"type": "dahai", "actor": 1, "pai": ron_pai})
    log += [{"type": "hora", "actor": 0, "target": end["target"],
             "deltas": end["deltas"], "ura_markers": ura}, {"type": "end_kyoku"}]
    return {
        "player_id": 0,
        "mjai_log": log,
        "review": {"kyokus": [{"end_status": [end], "entries": [
            {"state": {"tehai": tehai}}
        ]}]},
    }


def test_ura_hit_when_marker_dora_in_hand():
    # 里宝指示 3m → 宝牌 4m；手牌有 4m 即中
    doc = _ura_doc(self_reach=True, ura=["3m"],
                   tehai=["4m", "5m", "6m", "1p", "2p", "3p", "7s", "8s", "9s",
                          "1m", "1m", "5s", "5s", "5p"])
    got = reports.derive(doc)
    assert got["ura_win"] == 1
    assert got["ura_hit"] == 1


def test_ura_miss_when_no_dora_in_hand():
    doc = _ura_doc(self_reach=True, ura=["3m"],
                   tehai=["1m", "2m", "3m", "1p", "2p", "3p", "7s", "8s", "9s",
                          "1s", "1s", "5s", "5s", "5p"])
    got = reports.derive(doc)
    assert got["ura_win"] == 1
    assert got["ura_hit"] == 0


def test_ura_requires_self_reach():
    """没立直就不会翻里宝；ura_markers 即使有值也不计入。"""
    doc = _ura_doc(self_reach=False, ura=["3m"],
                   tehai=["4m", "5m", "6m", "1p", "2p", "3p", "7s", "8s", "9s",
                          "1m", "1m", "5s", "5s", "5p"])
    got = reports.derive(doc)
    assert got["ura_win"] == 0


def test_ura_ron_adds_winning_tile():
    """荣和手牌只有 13 张，放铳牌是里宝时必须补进来。"""
    doc = _ura_doc(
        self_reach=True, ura=["3m"],
        tehai=["1m", "2m", "3m", "1p", "2p", "3p", "7s", "8s", "9s",
               "1s", "1s", "5s", "5s"],
        ron_pai="4m",   # 4m 是里宝（3m 指示），但不在 13 张手牌里
    )
    got = reports.derive(doc)
    assert got["ura_win"] == 1
    assert got["ura_hit"] == 1


def test_ura_win_matches_reach_agari_on_real_shape():
    """ura_win 的分母应与立直和了局数一致，否则说明对齐错了。"""
    doc = _ura_doc(self_reach=True, ura=["3m"],
                   tehai=["4m"] * 14)
    got = reports.derive(doc)
    assert got["ura_win"] == 1
    assert got["reach_agari"] == 1


def test_ura_handles_double_ron():
    """一炮多响时 end_status 有多条 hora，要取本人那条，不能取 [0]。"""
    ends = [
        {"type": "hora", "actor": 1, "target": 2, "deltas": [0, 0, -6000, 0],
         "ura_markers": ["1m"]},   # 别人先和，指到 2m
        {"type": "hora", "actor": 0, "target": 2, "deltas": [0, 0, -6000, 0],
         "ura_markers": ["3m"]},   # 本人和，指到 4m
    ]
    doc = {
        "player_id": 0,
        "mjai_log": [
            {"type": "start_kyoku"},
            {"type": "reach_accepted", "actor": 0},
            {"type": "dahai", "actor": 2, "pai": "9p"},
            {"type": "hora", "actor": 1, "target": 2, "deltas": [0, 0, -6000, 0],
             "ura_markers": ["1m"]},
            {"type": "hora", "actor": 0, "target": 2, "deltas": [0, 0, -6000, 0],
             "ura_markers": ["3m"]},
            {"type": "end_kyoku"},
        ],
        "review": {"kyokus": [{"end_status": ends, "entries": [
            {"state": {"tehai": ["4m", "5m", "6m", "7m", "8m", "9m",
                                 "1p", "2p", "3p", "1s", "2s", "3s", "5s"]}}
        ]}]},
    }
    got = reports.derive(doc)
    assert got["ura_win"] == 1
    # 本人那条里宝是 3m→4m，手牌手握 4m，应命中；若误取 [0]（1m→2m）则不中
    assert got["ura_hit"] == 1


def test_daiminkan_counts_as_furo():
    doc = {
        "player_id": 0,
        "mjai_log": [
            {"type": "start_kyoku"},
            {"type": "daiminkan", "actor": 0, "target": 1},
            {"type": "hora", "actor": 0, "target": 2, "deltas": [3900, 0, -3900, 0]},
            {"type": "end_kyoku"},
        ],
    }
    got = reports.derive(doc)
    assert got["furo"] == 1
    assert got["furo_hands"] == 1
    assert got["furo_agari"] == 1


def test_double_ron_counts_once_per_kyoku():
    """一炮双响：houjuu 保事件次数（平均铳点用），houjuu_hands 保局数，分类按 立直 > 副露 > 默听。"""
    doc = {
        "player_id": 0,
        "mjai_log": [
            {"type": "start_kyoku"},
            {"type": "reach_accepted", "actor": 0},
            {"type": "reach_accepted", "actor": 2},  # actor 1 默听，actor 2 立直
            {"type": "hora", "actor": 1, "target": 0, "deltas": [-3900, 3900, 0, 0]},
            {"type": "hora", "actor": 2, "target": 0, "deltas": [-5200, 0, 5200, 0]},
            {"type": "end_kyoku"},
        ],
    }
    got = reports.derive(doc)
    assert got["houjuu"] == 2
    assert got["houjuu_hands"] == 1
    assert got["houjuu_points"] == -9100
    assert got["reach_houjuu"] == 1
    assert got["houjuu_reach"] == 1
    assert got["reach_expense"] == 9100
    # 先默听后立直仍归立直，保证 to_reach + to_furo <= houjuu_hands
    assert got["houjuu_to_reach"] == 1
    assert got["houjuu_to_furo"] == 0


def test_triple_ron_and_extra_end_kyoku_settle_houjuu_hands_once():
    """三家和或双响后紧接流局/重复 end_kyoku，houjuu_hands 与分类只结算 1 次。"""
    doc = {
        "player_id": 0,
        "mjai_log": [
            {"type": "start_kyoku"},
            {"type": "pon", "actor": 1},
            {"type": "hora", "actor": 1, "target": 0, "deltas": [-2000, 2000, 0, 0]},
            {"type": "hora", "actor": 2, "target": 0, "deltas": [-3900, 0, 3900, 0]},
            {"type": "hora", "actor": 3, "target": 0, "deltas": [-1000, 0, 0, 1000]},
            {"type": "ryukyoku", "deltas": [0, 0, 0, 0]},
            {"type": "end_kyoku"},
            {"type": "end_kyoku"},
        ],
    }
    got = reports.derive(doc)
    assert got["houjuu"] == 3
    assert got["houjuu_hands"] == 1
    assert got["houjuu_to_reach"] == 0
    assert got["houjuu_to_furo"] == 1


def test_reach_declare_houjuu_separated_from_accepted_reach_houjuu():
    """立直宣言牌瞬间被 ron 记入 reach_declare_houjuu，不混入立直成立后的 reach_houjuu。"""
    doc = {
        "player_id": 0,
        "mjai_log": [
            {"type": "start_kyoku"},
            {"type": "reach", "actor": 0},
            {"type": "dahai", "actor": 0, "pai": "5p"},
            {"type": "hora", "actor": 1, "target": 0, "deltas": [-5200, 5200, 0, 0]},
            {"type": "end_kyoku"},
        ],
    }
    got = reports.derive(doc)
    assert got["reach"] == 0
    assert got["reach_houjuu"] == 0
    assert got["reach_declare_houjuu"] == 1
    assert got["houjuu_hands"] == 1


def test_prior_reach_does_not_count_as_chased():
    """别人先立、本人后立直且无人再追立时，不算被追立。"""
    doc = _log(
        {"type": "start_kyoku"},
        {"type": "reach_accepted", "actor": 1},
        {"type": "reach_accepted", "actor": 0},
        {"type": "end_kyoku"},
    )
    got = reports.derive(doc)
    assert got["reach_chased"] == 0
    assert got["reach_chase"] == 1


def test_oya_vs_ko_detail_counts():
    """亲家（oya == seat）小局与和铳点数正确累计，子家不计入 oya_*。"""
    doc = _log(
        {"type": "start_kyoku", "oya": 0, "honba": 0},
        {"type": "hora", "actor": 0, "target": 1, "deltas": [12000, -12000, 0, 0]},
        {"type": "end_kyoku"},
        {"type": "start_kyoku", "oya": 0, "honba": 1},
        {"type": "hora", "actor": 2, "target": 0, "deltas": [-5200, 0, 5200, 0]},
        {"type": "end_kyoku"},
        {"type": "start_kyoku", "oya": 1, "honba": 0},
        {"type": "hora", "actor": 0, "target": 2, "deltas": [8000, 0, -8000, 0]},
        {"type": "end_kyoku"},
    )
    got = reports.derive(doc)
    assert got["oya_kyokus"] == 2
    assert got["oya_agari"] == 1
    assert got["oya_houjuu"] == 1
    assert got["oya_win_pts"] == 12000
    assert got["oya_deal_pts"] == 5200


def test_reports_upgrade_header_preserves_old_rows(tmp_path):
    """缺可选庄/闲列的老表应原地升级表头并保留已有 uuid，不触发整表删除。"""
    old_fields = [f for f in reports.FIELDS if f not in reports._OPTIONAL_FIELDS]
    p = tmp_path / "mortal_stats.csv"
    row = {f: "0" for f in old_fields}
    row["uuid"] = "u-old"
    p.write_text(",".join(old_fields) + "\n" + ",".join(row[f] for f in old_fields) + "\n", encoding="utf-8")

    assert reports.done_uuids(p) == {"u-old"}
    assert reports.upgrade_header(p) is True
    loaded = reports.read_csv(p)
    assert len(loaded) == 1 and loaded[0]["uuid"] == "u-old"
    assert "oya_kyokus" in loaded[0]


def test_reports_write_merged_preserves_404_and_overwrites_live(tmp_path):
    """reports._write_merged：404 过期局保留旧行，重取成功局覆写新列，空更新不动原文件。"""
    p = tmp_path / "mortal_stats.csv"
    old_a = {f: "0" for f in reports.FIELDS} | {"uuid": "u-404", "kyokus": "8"}
    old_b = {f: "0" for f in reports.FIELDS} | {"uuid": "u-ok", "kyokus": "10", "oya_kyokus": ""}
    reports.append_rows(p, [old_a, old_b])
    before_bytes = p.read_bytes()

    reports._write_merged(p, [old_a, old_b], [])
    assert p.read_bytes() == before_bytes

    new_b = {f: "0" for f in reports.FIELDS} | {"uuid": "u-ok", "kyokus": "10", "oya_kyokus": "3"}
    reports._write_merged(p, [old_a, old_b], [new_b])
    rows = {r["uuid"]: r for r in reports.read_csv(p)}
    assert set(rows) == {"u-404", "u-ok"}
    assert rows["u-404"]["kyokus"] == "8"
    assert rows["u-ok"]["oya_kyokus"] == "3"
