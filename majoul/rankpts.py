"""段位点（pt）与段位分走势。

口径取自牌谱屋开源实现（SAPikachu/amae-koromo，MIT）：

- 每局 pt = ceil((终局点数 − 25000)/1000 + RANK_DELTA[rank]) + MODE_DELTA[room][rank]，
  四位再减去当前段位的罚分。牌谱屋的 pt 不是抓来的，而是用终局点数和顺位按这个公式反推的；
  我们两者都有，所以能算同一条曲线，不需要额外抓取。
- 段位阶梯共 6 阶（初/士/杰/豪/圣/魂），每阶 3 星；每段有起始分（max/2）和升段线（max）。
  逐局累积 pt，得到「段内分」这条曲线。
- **切段依据是抓到的 ``dan`` 字段，不是 pt 越线**。pt 只用来描述段内位置，不反向推断
  升段——真实升段由牌谱屋记录，比用公式推更可靠。代价是两个已知简化：
  ① 首段从 max/2 起算，若数据从某一小段中途开始，起点会偏低；
  ② dan 缺失的局被跳过，轨迹上留缺口。
- 安定段位（estimateStableLevel）：从**当前段位**出发逐级试算，每一级用自己的罚分与
  该级主场的房间加算（杰金 / 豪玉 / 圣玉 / 魂王座），魂天换固定表。期望由正转负的
  相邻两级插值；一路为正到魂天 → 触顶，另给到魂天所需局数。当前段位本身为负时向下
  搜到本房间下限为止，不跨房间——「圣1 会掉到杰之间」不是玩家会做的事。
  闭式解 expected/(四位率×15) − 10 只保留做交叉校验：它把罚分近似成等斜率直线，
  只在豪/圣这段成立，算出超过圣3 会给出「圣127」这种不存在的段位。

交叉验证：用本数据集复算，Ms2 段从 1600 累积 +1620 到 3220（升段线 3200）、
Ms3 段从 1800 累积 +1822 到 3622（升段线 3600）——两次升段都在升段线附近越线，
说明公式与段位轨迹自洽。
"""

from __future__ import annotations

import math
import statistics as st
from collections import defaultdict

# 四麻南场常量（与牌谱屋 src/data/types/metadata.ts / level.ts 一致）
RANK_DELTA = [15, 5, -5, -15]
MODE_DELTA = {
    "Gold": [80, 40, 0, 0],
    "Jade": [110, 55, 0, 0],
    "Throne": [120, 60, 0, 0],
    # 东风战：同一房间但局数少，加算约为南场的一半（牌谱屋 metadata.ts）。
    # 漏掉这三档，东场局会被当成「不在表内」直接算 0 分，段位曲线就断在半路。
    "Gold East": [40, 20, 0, 0],
    "Jade East": [55, 30, 0, 0],
    "Throne East": [60, 30, 0, 0],
}
BASE_POINT = 25000

# 段位罚分（四位扣），索引 = (major-1)*3 + (minor-1)
PENALTY = [0, 0, 0, 20, 40, 60, 80, 100, 120, 165, 180, 195, 210, 225, 240, 255]
# 升段线（满点），同样索引；魂天单列
MAX_POINTS = [20, 80, 200, 600, 800, 1000, 1200, 1400, 2000, 2800, 3200, 3600, 4000, 6000, 9000]
LEVEL_NAMES = "初士杰豪圣魂"
DAN_MAJOR = {"Cl": 2, "Ex": 3, "Ms": 4, "St": 5}

# 段位 → 主场房间。杰只能打金；豪可打金/玉；圣可打玉/王座；魂只能打王座。
# 逐级搜索时按这张表换房间，而不是一路用当前房间的加算——否则越往上算越离谱。
LEVEL_ROOM = {3: "Gold", 4: "Jade", 5: "Jade", 6: "Throne"}
# 各房间的最低段位。向下搜索到此为止——「圣1 会掉到杰之间」不是玩家会做的事，
# 牌谱屋的 estimateStableLevel 也只在单一 mode 允许的段位里搜。
LEVEL_FLOOR = {"Gold": (3, 1), "Jade": (4, 1), "Throne": (5, 1)}
# 魂天不吃「终局点数 + 顺位」公式，改用固定表；这正是闭式解在魂天失控的原因
KONTEN_DELTA = {"Throne": [50, 20, -20, -50]}
KONTEN_MAJOR = 6
KONTEN_MAX_POINTS = 2000
STABLE_MIN_GAMES = 100

# ---- 三麻（三人麻将）----
# 牌谱屋 metadata.ts / level.ts 里三麻是独立的一套表：基准点 35000、
# 顺位差只有三档、房间加算只加一位、罚分比四麻更重。段位体系也与四麻互不相通，
# 所以只能整体切换，不能把三麻的顺位率套进四麻的表里。
BASE_POINT_3 = 35000
RANK_DELTA_3 = [15, 0, -15]
MODE_DELTA_3 = {
    "Gold": [105, 0, 0],
    "Jade": [160, 0, 0],
    "Throne": [240, 0, 0],
    # 三麻东风战同样单独一档
    "Gold East": [55, 0, 0],
    "Jade East": [75, 0, 0],
    "Throne East": [120, 0, 0],
}
PENALTY_3 = [0, 0, 0, 20, 40, 60, 80, 100, 120, 165, 190, 215, 240, 265, 290, 320]
KONTEN_DELTA_3 = {"Throne": [50, 0, -50]}

# 一套表的入口。seats 决定循环几档顺位，也决定罚分扣在最后一位上。
VARIANTS = {
    "4p": {
        "seats": 4,
        "base": BASE_POINT,
        "rank": RANK_DELTA,
        "mode": MODE_DELTA,
        "penalty": PENALTY,
        "konten": KONTEN_DELTA,
    },
    "3p": {
        "seats": 3,
        "base": BASE_POINT_3,
        "rank": RANK_DELTA_3,
        "mode": MODE_DELTA_3,
        "penalty": PENALTY_3,
        "konten": KONTEN_DELTA_3,
    },
}


def constants() -> dict:
    """公式常量，供前端在两处共用。

    筛选之后要重算段位轨迹与安定段位，这段计算必须和 Python 侧完全一致。
    把表发过去、而不是在 JS 里再抄一份，至少能保证「改了常量两边一起改」；
    公式本身两边各有一份实现，靠 tests/test_rankpts.py 与前端冒烟互相盯着。
    """
    return {
        "rankDelta": RANK_DELTA,
        "modeDelta": MODE_DELTA,
        "penalty": PENALTY,
        "maxPoints": MAX_POINTS,
        "danMajor": DAN_MAJOR,
        "levelNames": LEVEL_NAMES,
        "levelRoom": LEVEL_ROOM,
        "levelFloor": LEVEL_FLOOR,
        "kontenDelta": KONTEN_DELTA,
        "kontenMaxPoints": KONTEN_MAX_POINTS,
    }


def dan_parts(dan: str) -> tuple[int, int] | None:
    """St1 → (5, 1)。无法解析时返回 None。"""
    if not dan or len(dan) < 3:
        return None
    major = DAN_MAJOR.get(dan[:2])
    try:
        minor = int(dan[2])
    except ValueError:
        return None
    return (major, minor) if major and 1 <= minor <= 3 else None


def level_index(major: int, minor: int) -> int:
    return (major - 1) * 3 + minor - 1


def max_point(major: int, minor: int) -> int:
    if major >= 6:
        return 2000  # 魂天
    return MAX_POINTS[level_index(major, minor)]


def starting_point(major: int, minor: int) -> int:
    if major == 1:
        return 0
    return max_point(major, minor) // 2


def penalty_point(major: int, minor: int, variant: str = "4p") -> int:
    if major >= 6:
        return 0
    table = VARIANTS.get(variant, VARIANTS["4p"])["penalty"]
    return table[level_index(major, minor)]


def dan_label(dan: str) -> str:
    parts = dan_parts(dan)
    if not parts:
        return dan or "未知"
    major, minor = parts
    return f"{LEVEL_NAMES[major - 1]}{minor}"


def delta_point(
    game: dict,
    major: int,
    minor: int,
    *,
    trim: bool = True,
    include_penalty: bool = True,
    variant: str = "4p",
) -> int | float:
    """单局 pt。rank 用 1-based；room 不在表内时返回 0。

    四麻与三麻共用这条公式，只换 ``VARIANTS`` 里那套常量：顺位档数、房间加算、
    罚分表都不同，罚分同样扣在最后一位（三麻是三位，不是四位）。
    """
    cfg = VARIANTS.get(variant, VARIANTS["4p"])
    seats = cfg["seats"]
    room = game.get("room")
    rank = game.get("rank")
    score = game.get("scoreDelta")
    if room not in cfg["mode"] or rank not in range(1, seats + 1) or score is None:
        return 0
    value = (score / 1000) + cfg["rank"][rank - 1] + cfg["mode"][room][rank - 1]
    result = math.ceil(value) if trim else value
    if rank == seats and include_penalty:
        result -= penalty_point(major, minor, variant)
    return result


def build_segments(games: list[dict], variant: str = "4p") -> list[dict]:
    """按「连续相同的段位」切段，段内逐局累积 pt。

    只按段位切、不按房间切：同一段位里偶尔串一局别的房间（如圣1 里夹了一局王座间）
    不该被拆成两段，否则「当前段位离升段还差多少」会被碎片段算错。pt 仍按每局自己
    的房间计算——不同房间的 MODE_DELTA 不同，混着算会让分数失真。

    每段给出起始分、升段线、掉段线（0，低于即掉回上一小段）、逐局点序列（时间升序）
    与末点。前端据此画阶梯折线，并把每一段的起/满两个点都标出来。
    """
    ordered = sorted(
        [g for g in games if g.get("dan") and g.get("startTime")],
        key=lambda g: g["startTime"],
    )
    segments: list[dict] = []
    current: dict | None = None

    for game in ordered:
        parts = dan_parts(game["dan"])
        if not parts:
            continue
        major, minor = parts
        if current is None or current["dan"] != game["dan"]:
            start = starting_point(major, minor)
            if current:
                current["endPoint"] = current["points"][-1] if current["points"] else start
                current["games"] = len(current["points"]) - 1
                current["rooms"] = dict(current["_rooms"])
                current.pop("_rooms")
                segments.append(current)
            current = {
                "dan": game["dan"],
                "label": dan_label(game["dan"]),
                "startPoint": start,
                "maxPoint": max_point(major, minor),
                "dropPoint": 0,  # 低于 0 掉回上一小段（牌谱屋 getAdjustedLevel）
                "points": [start],
                "dates": [game["startTime"][:10]],
                # 与 points 对齐；首个元素是段起点，没有对应的局
                "uuids": [None],
                "_rooms": {},
            }
        current["_rooms"][game["room"]] = current["_rooms"].get(game["room"], 0) + 1
        point = current["points"][-1] + delta_point(game, major, minor, variant=variant)
        current["points"].append(point)
        current["dates"].append(game["startTime"][:10])
        current["uuids"].append(game.get("uuid"))

    if current:
        current["endPoint"] = current["points"][-1] if current["points"] else current["startPoint"]
        current["games"] = len(current["points"]) - 1
        current["rooms"] = dict(current["_rooms"])
        current.pop("_rooms")
        segments.append(current)
    return segments


def level_room(major: int, minor: int, fallback: str | None = None) -> str:
    """该段位主场的房间。未知段位退回 fallback（通常是数据里的主战房间）。"""
    return LEVEL_ROOM.get(major, fallback or "Jade")


def expected_point_agg(
    rates: list[float],
    avgs: list[float],
    major: int,
    minor: int,
    room: str,
    variant: str = "4p",
) -> float | None:
    """按某一级自己的规则算期望 pt，四麻 / 三麻共用一套代码。

    ``avgs`` 是各顺位的平均<b>终局点数</b>（绝对点数，不是差值）；罚分扣在最后
    一位上——四麻是四位，三麻是三位。
    """
    cfg = VARIANTS.get(variant)
    if not cfg:
        return None
    seats = cfg["seats"]
    if len(rates) < seats or len(avgs) < seats:
        return None
    if major >= KONTEN_MAJOR:
        deltas = cfg["konten"].get(room)
        return None if not deltas else sum(rates[i] * deltas[i] for i in range(seats))
    if room not in cfg["mode"]:
        return None
    penalty = cfg["penalty"][(major - 1) * 3 + minor - 1]
    total = 0.0
    for i in range(seats):
        value = math.ceil((avgs[i] - cfg["base"]) / 1000 + cfg["rank"][i]) + cfg["mode"][room][i]
        if i == seats - 1:
            value -= penalty
        total += rates[i] * value
    return total


def expected_point(
    rates: list[float], avgs: list[float], major: int, minor: int, room: str
) -> float | None:
    """按「某一级自己的规则」算每局期望 pt。

    罚分随段位变、房间加算随房间变、魂天换固定表——闭式解把这三件事都当成常数，
    所以一旦算出超过圣 3，它给的数字（例如「圣127」）没有意义。
    """
    return expected_point_agg(rates, avgs, major, minor, room, "4p")


def games_to_konten_agg(
    rates: list[float],
    avgs: list[float],
    major: int,
    minor: int,
    score: float,
    variant: str = "4p",
) -> int | None:
    """从当前段位与段内分出发，按各级期望 pt 累加，走到魂天要多少局。

    只在「一路为正」时才有意义；中途某一级期望 ≤ 0，就永远到不了。
    """
    total = 0
    for _ in range(20):
        if major >= KONTEN_MAJOR:
            return total
        expect = expected_point_agg(
            rates, avgs, major, minor, level_room(major, minor), variant
        )
        if not expect or expect <= 0:
            return None
        total += math.ceil(max(0.0, max_point(major, minor) - score) / expect)
        major, minor = (major + 1, 1) if minor >= 3 else (major, minor + 1)
        if major >= KONTEN_MAJOR:
            return total
        score = starting_point(major, minor)
    return None


def games_to_konten(
    rates: list[float], avgs: list[float], major: int, minor: int, score: float
) -> int | None:
    return games_to_konten_agg(rates, avgs, major, minor, score, "4p")


def search_stable_agg(
    rates: list[float],
    avgs: list[float],
    *,
    start_major: int,
    start_minor: int,
    score: float | None = None,
    room: str | None = None,
    variant: str = "4p",
    games: int = 0,
) -> dict:
    """逐级搜索安定段位。四麻与三麻共用，只换一套常量。

    三麻没有逐局记录，但有 ``rank_rates`` 与 ``rank_avg_score``，聚合成
    rates / avgs 之后走的完全是同一条路——这样两边的「安定段位」含义一致。
    """
    cfg = VARIANTS.get(variant)
    if not cfg:
        return {"insufficient": True, "reason": "room", "games": games, "room": room}
    seats = cfg["seats"]
    if len(rates) < seats or len(avgs) < seats:
        return {"insufficient": True, "reason": "room", "games": games, "room": room}
    if not rates[seats - 1]:
        return {"insufficient": True, "reason": "noFourth", "games": games, "room": room}

    def step_at(major: int, minor: int) -> dict | None:
        room_here = level_room(major, minor, room)
        value = expected_point_agg(rates, avgs, major, minor, room_here, variant)
        if value is None:
            return None
        label = f"{LEVEL_NAMES[major - 1]}{minor}" if major < KONTEN_MAJOR else "魂天"
        return {"label": label, "room": room_here, "expected": round(value, 2)}

    # 从当前段位出发，不是从杰1。牌谱屋 estimateStableLevel 也从 metadata.level 开始：
    # 从杰1 起步会把「圣1 用最近 100 场的差数据」算成「杰2」——零点确实在杰段，
    # 但玩家不会去打杰之间，这个结论没有意义。
    first = step_at(start_major, start_minor)
    ladder: list[dict] = [first] if first else []
    crossing: dict | None = None
    downward = bool(first and first["expected"] <= 0)

    if first and not downward:
        major, minor = start_major, start_minor
        while major < KONTEN_MAJOR:
            major, minor = (major + 1, 1) if minor >= 3 else (major, minor + 1)
            here = step_at(major, minor)
            if here is None:
                break
            ladder.append(here)
            prev = ladder[-2]
            if prev["expected"] > 0 >= here["expected"]:
                span = prev["expected"] - here["expected"]
                crossing = {
                    "from": prev["label"],
                    "to": here["label"],
                    "frac": round(prev["expected"] / span, 4) if span else 0.0,
                    "crossRoom": prev["room"] != here["room"],
                }
                break
    elif first:
        # 当前段位为负 → 向下走，到该房间下限为止。不跨房间：
        # 「你会掉到杰之间」不是玩家会做的事，牌谱屋也只在单一 mode 内搜。
        floor = LEVEL_FLOOR.get(level_room(start_major, start_minor, room), (3, 1))
        m, k = start_major, start_minor
        while (m, k) != floor:
            m, k = (m - 1, 3) if k <= 1 else (m, k - 1)
            here = step_at(m, k)
            if here is None:
                break
            ladder.append(here)
            if here["expected"] > 0:
                crossing = {
                    "from": here["label"],
                    "to": here["label"],
                    "frac": 0.0,
                    "crossRoom": False,
                    "downward": True,
                }
                break

    top = ladder[-1] if ladder else None
    saturated = bool(not downward and top and top["expected"] > 0)
    below_floor = bool(downward and not crossing)

    out: dict = {
        "variant": variant,
        "room": room,
        "games": games,
        "rates": [round(r, 4) for r in rates],
        "lastRate": round(rates[-1] * 100, 2),
        "start": f"{LEVEL_NAMES[start_major - 1]}{start_minor}",
        "ladder": ladder,
        "saturated": saturated,
        "belowFloor": below_floor,
    }
    if seats == 4:
        out["fourthRate"] = round(rates[3] * 100, 2)
    if crossing and crossing.get("downward"):
        out["label"] = f"{crossing['from']}（{top['expected']:+.2f}）"
    elif crossing:
        out["label"] = f"{crossing['from']}+{crossing['frac']:.2f}"
        out["crossRoom"] = crossing["crossRoom"]
    elif saturated:
        out["label"] = "魂+"
        out["drift"] = round(top["expected"], 2)
        if score is not None:
            out["gamesToKonten"] = games_to_konten_agg(
                rates, avgs, start_major, start_minor, float(score), variant
            )
    else:
        out["label"] = f"{ladder[-1]['label']}-"
    return out


def search_stable_level(
    games: list[dict], room: str | None = None, *, min_games: int = STABLE_MIN_GAMES
) -> dict | None:
    """逐级搜索安定段位（牌谱屋 estimateStableLevel 的口径）。

    从当前段位到魂天逐级算期望 pt，每一级用自己的罚分与该段位主场的房间加算；
    取「由正转负」的相邻两级插值。到魂天仍为正 → 触顶，另给到魂天的局数。
    """
    rows = [g for g in games if g.get("rank") in (1, 2, 3, 4) and g.get("scoreDelta") is not None]
    if room:
        rows = [g for g in rows if g.get("room") == room]
    n = len(rows)
    if n < min_games:
        return {"insufficient": True, "reason": "few", "games": n, "room": room}
    counts = [sum(1 for g in rows if g["rank"] == r) for r in (1, 2, 3, 4)]
    rates = [c / n for c in counts]
    if not rates[3]:
        return {"insufficient": True, "reason": "noFourth", "games": n, "room": room}
    avgs = [
        st.mean(BASE_POINT + g["scoreDelta"] for g in rows if g["rank"] == r) if counts[r - 1] else BASE_POINT
        for r in (1, 2, 3, 4)
    ]

    latest = next(
        (g for g in sorted(rows, key=lambda x: x.get("startTime") or "", reverse=True) if g.get("dan")),
        None,
    )
    parts = dan_parts(latest["dan"]) if latest and latest.get("dan") else None
    start_major, start_minor = parts if parts else (3, 1)
    start_score = latest.get("danScore") if latest else None

    out = search_stable_agg(
        rates,
        avgs,
        start_major=start_major,
        start_minor=start_minor,
        score=start_score,
        room=room,
        variant="4p",
        games=n,
    )
    out["start"] = f"{LEVEL_NAMES[start_major - 1]}{start_minor}"
    return out


def stable_level(games: list[dict], room: str | None = None) -> dict | None:
    """安定段位（牌谱屋 estimateStableLevel2 口径）。

    只用同一房间的对局：牌谱屋按单一房间南场统计，混房间会把不同 pt 表加在一起。
    只支持玉/王座：牌谱屋对这两个房间用闭式解，其余房间（金之间等）因罚分表不同
    会回退到逐步搜索 estimateStableLevel，算法完全不同。这里不对金之间套闭式解——
    宁可返回 None，也不给一个口径错误的数字。
    """
    if room not in ("Jade", "Throne"):
        return None
    rows = [g for g in games if g.get("rank") in (1, 2, 3, 4) and g.get("scoreDelta") is not None]
    rows = [g for g in rows if g.get("room") == room]
    if len(rows) < 100:
        return None

    counts = [sum(1 for g in rows if g["rank"] == r) for r in (1, 2, 3, 4)]
    n = len(rows)
    rates = [c / n for c in counts]
    if not rates[3]:
        return None
    avgs = [
        st.mean(25000 + g["scoreDelta"] for g in rows if g["rank"] == r + 1) if counts[r] else BASE_POINT
        for r in range(4)
    ]

    # 用最高段的罚分口径算各顺位 pt（不 trim、不含罚分），与牌谱屋 estimateStableLevel2 一致
    components = [delta_point({"room": room or rows[0]["room"], "rank": r + 1, "scoreDelta": avgs[r] - BASE_POINT},
                              major=5, minor=1, trim=True, include_penalty=False) for r in range(4)]
    expected = sum(rates[i] * components[i] for i in range(4))
    result = expected / (rates[3] * 15) - 10

    # formatStableLevel2：level >= 4 显示为「圣(level−3)」，否则「豪(level)」
    if result >= 4:
        label = f"圣{result - 3:.2f}"
    else:
        label = f"豪{result:.2f}"

    return {
        "room": room,
        "games": n,
        "level": round(result, 4),
        "label": label,
        "expectedPoint": round(expected, 3),
        "components": components,
        "fourthRate": round(rates[3] * 100, 2),
    }


def game_scores(games: list[dict], variant: str = "4p") -> dict[str, float]:
    """每局打完时的段内分，供前端按筛选条件直接连点。

    不在这里回填到 games：``dataset.build`` 的 sourceHash 是对 games 序列化算的，
    一旦这个函数修改入参，同一份数据调用两次会得到不同的 hash。
    """
    out: dict[str, float] = {}
    for seg in build_segments(games, variant):
        for uuid, score in zip(seg["uuids"][1:], seg["points"][1:]):
            if uuid:
                out[uuid] = score
    return out


def build(games: list[dict]) -> dict | None:
    """生成可嵌入 dataset 的段位分结构。无段位数据时返回 None。"""
    segments = build_segments(games)
    if not segments:
        return None
    # 主战房间：对局最多的房间；牌谱屋按单一房间统计，基准也要用同一房间
    by_room: dict[str, int] = defaultdict(int)
    for g in games:
        if g.get("room"):
            by_room[g["room"]] += 1
    main_room = max(by_room, key=by_room.get) if by_room else None

    stable = stable_level(games, main_room)
    # 逐级搜索版：跨房间、逐级罚分，能把「强到超出当前房间」算成魂+ 与到魂天的局数
    stable_search = search_stable_level(games, main_room)

    # uuids 只服务于 game_scores()，不进产物
    for seg in segments:
        seg.pop("uuids", None)

    # 当前段位取最近一局
    latest = next((g for g in sorted(games, key=lambda x: x.get("startTime") or "", reverse=True) if g.get("dan")), None)
    return {
        "segments": segments,
        "mainRoom": main_room,
        "latestDan": latest["dan"] if latest else None,
        "latestDanLabel": dan_label(latest["dan"]) if latest else None,
        "stable": stable,
        "stableSearch": stable_search,
        # 前端按筛选重算时要用同一套常量表
        "constants": constants(),
        "scope": "牌谱屋四麻南场公开公式，按终局点数与顺位反推每段 pt",
    }
