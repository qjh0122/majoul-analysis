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
- 安定段位（estimateStableLevel2）：找使「各顺位 pt 的加权期望」为零的假想段位。
  玉/王座用闭式解 expected/(四位率×15) − 10；它天然带上限（魂天封顶），
  超出阶梯时表示「强到该房间的段位表已无法容纳」，是强度信号，不是错误。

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
}
BASE_POINT = 25000

# 段位罚分（四位扣），索引 = (major-1)*3 + (minor-1)
PENALTY = [0, 0, 0, 20, 40, 60, 80, 100, 120, 165, 180, 195, 210, 225, 240, 255]
# 升段线（满点），同样索引；魂天单列
MAX_POINTS = [20, 80, 200, 600, 800, 1000, 1200, 1400, 2000, 2800, 3200, 3600, 4000, 6000, 9000]
LEVEL_NAMES = "初士杰豪圣魂"
DAN_MAJOR = {"Cl": 2, "Ex": 3, "Ms": 4, "St": 5}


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
    return (major, minor) if major else None


def level_index(major: int, minor: int) -> int:
    return (major - 1) * 3 + minor - 1


def max_point(major: int, minor: int) -> int:
    if major >= 6:
        return 2000  # 魂天
    return MAX_POINTS[level_index(major, minor)]


def starting_point(major: int, minor: int) -> int:
    if major == 1:
        return 0
    return max_point(major, minor) / 2


def penalty_point(major: int, minor: int) -> int:
    if major >= 6:
        return 0
    return PENALTY[level_index(major, minor)]


def dan_label(dan: str) -> str:
    parts = dan_parts(dan)
    if not parts:
        return dan or "未知"
    major, minor = parts
    return f"{LEVEL_NAMES[major - 1]}{minor}"


def delta_point(game: dict, major: int, minor: int, *, trim: bool = True, include_penalty: bool = True) -> int | float:
    """单局 pt。rank 用 1-based；room 不在表内时返回 0。"""
    room = game.get("room")
    rank = game.get("rank")
    score = game.get("scoreDelta")
    if room not in MODE_DELTA or rank not in (1, 2, 3, 4) or score is None:
        return 0
    value = (score / 1000) + RANK_DELTA[rank - 1] + MODE_DELTA[room][rank - 1]
    result = math.ceil(value) if trim else value
    if rank == 4 and include_penalty:
        result -= penalty_point(major, minor)
    return result


def build_segments(games: list[dict]) -> list[dict]:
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
        point = current["points"][-1] + delta_point(game, major, minor)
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


def game_scores(games: list[dict]) -> dict[str, float]:
    """每局打完时的段内分，供前端按筛选条件直接连点。

    不在这里回填到 games：``dataset.build`` 的 sourceHash 是对 games 序列化算的，
    一旦这个函数修改入参，同一份数据调用两次会得到不同的 hash。
    """
    out: dict[str, float] = {}
    for seg in build_segments(games):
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
        # 前端按筛选重算时要用同一套常量表
        "constants": constants(),
        "scope": "牌谱屋四麻南场公开公式，按终局点数与顺位反推每段 pt",
    }
