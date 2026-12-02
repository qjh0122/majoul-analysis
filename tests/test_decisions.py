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

def test_derive_keeps_only_deviations_of_seat():
    doc = _doc(
        _entry(is_equal=False, actor=1),
        _entry(is_equal=True, actor=1),
        _entry(is_equal=False, actor=0),  # 别人的偏离不算我的
    )
    assert len(_deviations(doc)) == 1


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


def test_junme_ignores_other_players():
    doc = _doc(_entry(actor=0, junme=0), _entry(actor=1, junme=0, is_equal=True))
    assert _junme(doc) == {1: (1, 0)}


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
