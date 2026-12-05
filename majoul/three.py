"""三麻（三人麻将）聚合数据抓取与数据集生成。

牌谱屋的三麻在 ``pl3`` 接口下，与四麻 ``pl4`` 只差一个路径段。逐局记录
（``player_records``）需要 CAP 验证码（429 + ``x-cap-token-required``），这里不碰；
只取两个不需要验证码的聚合接口：

* ``player_stats``：局数、段位、段位分、顺位率、各顺位平均终局点
* ``player_extended_stats``：和了率、放铳率等，牌谱屋从牌谱算出的聚合值

因此三麻没有逐局数据：没有 pt 走势、没有对局列表、没有 Mortal 评分
（mjai 只收四麻半庄）。但 ``player_stats`` 带 ``rank_rates`` 与
``rank_avg_score``，所以「总览」与「段位」两块都能算——安定段位走的是和四麻
同一条逐级搜索，只换一套常量。其余四个视图需要逐局记录，页面上不出现。

一个玩家可能同时有三金南与三玉南的记录（段位分各自独立），所以一份数据集里
按房间存多份聚合，页面上用房间 chips 切换，和四麻的「房间单选」保持一致。

计分与四麻的差别（牌谱屋 ``metadata.ts`` / ``level.ts``）：

========  ==============  ==============================
项目      四麻            三麻
========  ==============  ==============================
基准点    25000           35000
顺位差    [15,5,-5,-15]   [15,0,-15]
房间加算  金 80/40        三金 105（只加一位）
罚分表    LEVEL_PENALTY   LEVEL_PENALTY_3（豪/圣更重）
========  ==============  ==============================
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

import requests

from .config import WEB_DIR
from .rankpts import LEVEL_NAMES, MAX_POINTS, VARIANTS, search_stable_agg

API = "https://5-data.amae-koromo.com/api/v2/pl3"
MODE_ROOM = {"22": "Gold", "24": "Jade", "26": "Throne"}
ROOM_CN = {"Gold": "三金南", "Jade": "三玉南", "Throne": "三王座南"}
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

# 三麻南场常量，取自牌谱屋 src/data/types/metadata.ts 与 level.ts
RANK_DELTA_3 = [15, 0, -15]
MODE_DELTA_3 = {"Gold": [105, 0, 0], "Jade": [160, 0, 0], "Throne": [240, 0, 0]}
BASE_POINT_3 = 35000
PENALTY_3 = [0, 0, 0, 20, 40, 60, 80, 100, 120, 165, 190, 215, 240, 265, 290, 320]
KONTEN_DELTA_3 = {"Throne": [50, 0, -50]}
# 安定段位的最小样本：与前端 SMALL_SAMPLE 一致，低于这个数只报「样本不足」
STABLE_MIN_GAMES = 20


def _range() -> tuple[int, int]:
    """牌谱屋用毫秒时间戳；起点固定 2009-01-01，终点取当前时间。"""
    return 1262304000000, int(time.time() * 1000)


def fetch_mode(player_id: int, mode: str, timeout: int = 30) -> tuple[dict, dict] | None:
    """取一个房间的聚合；该房间没有记录时返回 None（牌谱屋给 404）。"""
    start, end = _range()
    stats = requests.get(
        f"{API}/player_stats/{player_id}/{start}/{end}?mode={mode}",
        headers=UA,
        timeout=timeout,
    )
    if stats.status_code == 404:
        return None
    stats.raise_for_status()
    body = stats.json()
    if not body.get("count"):
        return None

    ext = requests.get(
        f"{API}/player_extended_stats/{player_id}/{start}/{end}?mode={mode}",
        headers=UA,
        timeout=timeout,
    )
    return body, (ext.json() if ext.status_code == 200 else {})


def level_of(level_id: int) -> dict:
    """20302 → 杰2 / 满点 1400。``id // 10000`` 是 1 四麻、2 三麻，这里只取段位。"""
    real = level_id % 10000
    major, minor = real // 100, real % 100
    if not 1 <= major <= 6 or not 1 <= minor <= 3:
        return {"label": str(level_id), "score": 0, "max": 0, "id": level_id}
    index = (major - 1) * 3 + minor - 1
    return {
        "label": f"{LEVEL_NAMES[major - 1]}{minor}",
        "score": 0,
        "max": MAX_POINTS[index],
        "id": level_id,
    }


def _parts_from_label(label: str) -> tuple[int, int] | None:
    """「杰3」→ (3, 3)。段位名是中文，不能走 dan_parts 的 Cl/Ex 前缀表。"""
    if not label or len(label) < 2:
        return None
    major = LEVEL_NAMES.find(label[0]) + 1
    try:
        minor = int(label[1:])
    except ValueError:
        return None
    return (major, minor) if major and 1 <= minor <= 3 else None


def _room_payload(mode: str, stats: dict, ext: dict) -> dict:
    level = level_of(int((stats.get("level") or {}).get("id") or 0))
    level["score"] = (stats.get("level") or {}).get("score") or 0
    top = level_of(int((stats.get("max_level") or {}).get("id") or 0))
    top["score"] = (stats.get("max_level") or {}).get("score") or 0
    room = MODE_ROOM[mode]
    rates = stats.get("rank_rates") or []
    avgs = stats.get("rank_avg_score") or []
    count = int(stats.get("count") or 0)

    # 三麻同样有 rank_rates 与 rank_avg_score，所以安定段位能算——走的是和四麻
    # 同一条逐级搜索，只换一套常量（基准 35000、三档顺位、罚分更重）。
    parts = _parts_from_label(level["label"])
    if count < STABLE_MIN_GAMES or not parts or len(rates) < 3 or len(avgs) < 3:
        stable = {
            "insufficient": True,
            "reason": "few" if count < STABLE_MIN_GAMES else "room",
            "games": count,
            "room": room,
            "variant": "3p",
        }
    else:
        stable = search_stable_agg(
            rates,
            avgs,
            start_major=parts[0],
            start_minor=parts[1],
            score=level["score"],
            room=room,
            variant="3p",
            games=count,
        )

    return {
        "mode": int(mode),
        "room": room,
        "roomLabel": ROOM_CN[room],
        "count": count,
        "avgRank": stats.get("avg_rank"),
        "rankRates": rates,
        "rankAvgScore": avgs,
        "negativeRate": stats.get("negative_rate"),
        "level": level,
        "maxLevel": top,
        "stable": stable,
        "extended": {
            k: v
            for k, v in ext.items()
            if k not in ("id", "count", "played_modes", "最近大铳")
        },
    }


def build(
    player_id: int,
    out: Path | None = None,
    modes: tuple[str, ...] = ("22", "24", "26"),
) -> Path:
    rooms: dict[str, dict] = {}
    nickname = None
    for mode in modes:
        got = fetch_mode(player_id, mode)
        if not got:
            continue
        stats, ext = got
        nickname = nickname or stats.get("nickname")
        payload = _room_payload(mode, stats, ext)
        rooms[payload["room"]] = payload

    if not rooms:
        raise SystemExit(f"牌谱屋没有 {player_id} 的三麻记录")

    total = sum(r["count"] for r in rooms.values())
    default = max(rooms.items(), key=lambda kv: kv[1]["count"])[0]
    data = {
        "variant": "3p",
        "player": {"name": nickname or str(player_id), "sapkId": player_id},
        "games": [],
        "stats": {"total": total, "analyzed": 0, "lastGame": None},
        "rooms": rooms,
        "defaultRoom": default,
        "rankPoints": {
            "constants": {
                "rankDelta": RANK_DELTA_3,
                "modeDelta": MODE_DELTA_3,
                "penalty": PENALTY_3,
                "maxPoints": MAX_POINTS,
                "levelNames": LEVEL_NAMES,
                "kontenDelta": KONTEN_DELTA_3,
                "basePoint": BASE_POINT_3,
                "variant": "3p",
            }
        },
        "capabilities": ["overview", "rank", "rooms"],
        "importedAt": datetime.now().isoformat(timespec="seconds"),
    }

    target = out or (WEB_DIR / "data" / f"dataset-3p-{player_id}.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return target


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m majoul three",
        description="抓三麻聚合数据，生成 dataset-3p-<ID>.json（无逐局记录）",
    )
    ap.add_argument("--player-id", type=int, required=True)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args(argv)

    path = build(args.player_id, args.out)
    data = json.loads(path.read_text(encoding="utf-8"))
    print(f"输出 {path}")
    print(f"  {data['player']['name']} · 共 {data['stats']['total']} 局")
    for room, item in data["rooms"].items():
        print(
            f"    {item['roomLabel']:<6} {item['count']:>3} 局 · "
            f"{item['level']['label']} {item['level']['score']}/{item['level']['max']} · "
            f"平均顺位 {item['avgRank']:.2f}"
        )
    return 0
