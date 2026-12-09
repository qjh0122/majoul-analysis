"""小样本与空态不能「照算然后不管」。

用 0 / 1 / 6 / 20 / 40 局的数据把六个视图扫过两轮，踩出来的都是同一类问题：
样本不够时仍然给出一个看起来像结论的东西（空白坐标系、一根铺满整幅的柱子、
一格 3 局算出的「一位 75%」、100% 的「立直后和牌」、把筛空了说成「缺少
mortal_stats.csv」）。

这里锁住三件事：阈值是有名有姓的常量、不足时给的是「原因」而不是「结果」、
空态要把「没对局 / 没数据 / 没跑回填」分清楚——混成一句就会指错下一步。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "web" / "js"
VIEWS = (ROOT / "views.js").read_text(encoding="utf-8")
CHARTS = (ROOT / "charts.js").read_text(encoding="utf-8")
CORE = (ROOT / "core.js").read_text(encoding="utf-8")


def test_quad_matrix_needs_forty_games() -> None:
    """门槛 40 局 = 每格约 10 局。20 局时每格只有 3–9 局，比例会被当成结论。"""
    assert re.search(r"const QUAD_MIN_GAMES = 40;", VIEWS)
    assert "withStats.length < QUAD_MIN_GAMES" in VIEWS


def test_histogram_refuses_to_draw_a_distribution_from_a_few_points() -> None:
    assert re.search(r"const HIST_MIN_SAMPLES = 12;", CHARTS)
    assert "values.length < HIST_MIN_SAMPLES" in CHARTS


def test_rating_bins_need_twenty_games() -> None:
    """4 个等频箱：12 局时每箱 3 个点，四分位数就是那 3 个值本身。"""
    block = CHARTS[CHARTS.index("export function renderRatingBins") :]
    assert "if (n < 20)" in block
    assert "n < 12" not in block


def test_empty_room_chart_does_not_draw_a_bare_baseline() -> None:
    """0 局时只剩一根 2.5 基准线，比空白更像坏了。"""
    block = CHARTS[CHARTS.index("export function renderRoomChart") :]
    head = block[: block.index("let rooms =")]
    assert "if (!present.length)" in head
    assert "当前筛选条件下没有对局" in head


def test_stats_card_separates_empty_filter_from_missing_backfill() -> None:
    block = VIEWS[VIEWS.index("export function renderStats") :]
    head = block[: block.index("if (tabs) tabs.innerHTML = \"\"")]
    # 三态：筛空了 / 这批对局没牌效率 / 整体没跑过 reports
    assert "当前筛选条件下没有对局" in head
    assert "没有牌效率数据" in head
    assert "缺少 mortal_stats.csv" in head
    assert "datasetHasStats" in head


def test_stable_level_reports_why_it_cannot_compute() -> None:
    """四种原因（筛空 / 房间不适用 / 没有四位局 / 局数不够）以前都写成「只有 0 局」。"""
    for reason in ('reason: "room"', 'reason: "few"', 'reason: "noFourth"'):
        assert reason in CORE, f"searchStableLevel 缺少 {reason}"
    block = VIEWS[VIEWS.index("export function renderStableLevel") :]
    head = block[: block.index("host.innerHTML = stableCardHtml")]
    for key in ("empty", "room", "noFourth"):
        assert key + ":" in head, f"安定段位空态缺少 {key} 分支"
    # 局数不够不再是内联三元：房间由段位决定、该房间局数不足时要单独说清
    assert "stableMissing(" in head
    assert "逐级搜索至少要" in VIEWS
    # 金之间现在也能算（逐级搜索），所以不再写「不计算安定段位」；
    # 只在牌谱屋的表里找不到对应房间时才报错
    assert "没有可用的段位表" in head


def test_stable_cards_share_one_markup_between_variants() -> None:
    """四麻与三麻的安定段位卡必须是同一份 DOM。

    曾经两边各写一份，字段名（四位率/三位率）、顺序、副标题都不一致，
    两张页面并排就能看出差别。现在统一走 stableCardHtml / stableMissing。
    """
    assert "function stableCardHtml(" in VIEWS
    assert "function stableMissing(" in VIEWS
    # 两个渲染入口都必须调用它，而不是自己拼 stable-grid
    for fn in ("export function renderStableLevel", "export function renderThreeRank"):
        block = VIEWS[VIEWS.index(fn) :]
        block = block[: block.index("\nexport function", 10) if "\nexport function" in block[10:] else len(block)]
        assert "stableCardHtml(stable" in block, f"{fn} 没有走共用的安定段位卡"
    # 三麻不再单独拼一份卡片
    assert 'class="stable-grid"' not in VIEWS[VIEWS.index("export function renderThreeRank") :]


def test_baseline_deltas_are_not_coloured_on_small_samples() -> None:
    """红绿是结论。9 小局就把一位率差出 24pp，不能先上色再写「差值不可比」。"""
    assert "const comparable = t.kyoku >= 100;" in VIEWS
    assert "if (comparable && dir !== \"none\"" in VIEWS


def test_avg_rank_footnote_does_not_judge_on_small_samples() -> None:
    block = VIEWS[VIEWS.index("export function renderKpis") :]
    head = block[: block.index("document.getElementById(\"kpiGrid\")")]
    assert "SMALL_SAMPLE" in head
    assert "暂不比较" in head


def test_current_segment_separates_no_games_from_no_dan_column() -> None:
    block = VIEWS[VIEWS.index("export function renderCurrentSegment") :]
    head = block[: block.index("const seg = segs[segs.length - 1]")]
    assert "这些对局没有段位列" in head
    assert "当前筛选条件下没有对局" in head


def test_stat_tabs_warn_when_denominator_is_tiny() -> None:
    """「立直后和牌 100.0%」在 3 局样本上就是 3/3，光看百分号读不出来。"""
    start = VIEWS.index("export function renderStats")
    block = VIEWS[start : VIEWS.index("export function renderProcessOutcome")]
    assert "mainDenom" in block
    assert "比例仅供参考" in block


def test_selfcheck_states_its_scope_at_the_top() -> None:
    """这张卡固定吃全量，与筛选结果同屏。范围必须写在卡片最上面，
    只在页脚补一句「不受筛选影响」会被上方的绿条盖过去。"""
    start = VIEWS.index("export function renderSelfcheck")
    block = VIEWS[start : VIEWS.index("/* ------------------------------ 牌效率")]
    assert "sc-scope" in block
    assert "本卡仍用全部" in block
    assert "不随上方筛选变化" in block
    # 页脚那句已经并进横幅，不能两处各写一遍
    assert "不受上方筛选影响" not in block
