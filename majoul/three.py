"""三麻（三人麻将）数据抓取与数据集生成。

数据来自两处，各有分工：

* **聚合**：``pl3`` 接口的 ``player_stats`` 与 ``player_extended_stats``，免验证码，
  给局数、段位分、顺位率、各顺位平均终局点、和了率放铳率。
* **逐局**：姊妹站点 ``ikeda.sapk.ch`` 的对局列表，走浏览器读已渲染的行。接口
  ``player_records`` 要 CAP 令牌（429 + ``x-cap-token-required``），但页面自己会
  兑换令牌再把列表渲染出来——和四麻同一条路，只是主站会把 21–26 这些模式码
  重定向到四麻，必须换域名。

有了逐局清单，段位分走势就能直接按「第 N 局」画出来，和四麻共用一条
``build_segments``。仍然缺的是 Mortal 评分（mjai 只收四麻半庄），所以三麻没有
Rating、牌效率与逐手复盘。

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
import csv
import json
import time
from datetime import datetime
from pathlib import Path

import requests

from .config import ROOT, WEB_DIR
from .rankpts import (
    DAN_MAJOR,
    LEVEL_FLOOR,
    LEVEL_NAMES,
    LEVEL_ROOM,
    MAX_POINTS,
    VARIANTS,
    build_segments,
    dan_parts,
    delta_point,
    game_scores,
    max_point,
    search_stable_agg,
    starting_point,
)

API = "https://5-data.amae-koromo.com/api/v2/pl3"
MODE_ROOM = {
    "21": "Gold East",
    "22": "Gold",
    "23": "Jade East",
    "24": "Jade",
    "25": "Throne East",
    "26": "Throne",
}
ROOM_CN = {
    "Gold": "三金南",
    "Jade": "三玉南",
    "Throne": "三王座南",
    "Gold East": "三金东",
    "Jade East": "三玉东",
    "Throne East": "三王座东",
}
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

# 三麻那套常量只在 rankpts.VARIANTS 里定义一次，这里取引用而不是再抄一份数值：
# 抄一份的结果是改了罚分表两边不同步，而且还不会报错。
_THREE = VARIANTS["3p"]
RANK_DELTA_3 = _THREE["rank"]
MODE_DELTA_3 = _THREE["mode"]
BASE_POINT_3 = _THREE["base"]
PENALTY_3 = _THREE["penalty"]
KONTEN_DELTA_3 = _THREE["konten"]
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
    valid_minor = minor >= 1 if major == 6 else 1 <= minor <= 3
    if not 1 <= major <= 6 or not valid_minor:
        return {"label": str(level_id), "score": 0, "max": 0, "id": level_id}
    return {
        "label": f"{LEVEL_NAMES[major - 1]}{minor}",
        "score": 0,
        "max": max_point(major, minor),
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
    valid_minor = minor >= 1 if major == 6 else 1 <= minor <= 3
    return (major, minor) if major and valid_minor else None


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


def load_games(path: Path) -> list[dict]:
    """读三麻清单，转成与四麻同构的逐局记录。

    三麻的终局点数以 35000 为基准，``scoreDelta`` 直接减基准点即可；pt 与段内分
    仍走 ``rankpts``，只把 variant 换成 ``3p``——两套表除了常量完全同构，所以
    走势、分段、升段线不需要各写一份。
    """
    if not path.exists():
        return []
    out: list[dict] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if not row.get("uuid"):
                continue
            raw_score = (row.get("score") or "").strip()
            raw_rank = (row.get("rank") or "").strip()
            if not raw_score or not raw_rank:
                continue
            try:
                score = int(raw_score)
                rank = int(raw_rank)
            except ValueError:
                continue
            parts = dan_parts((row.get("dan") or "").strip())
            game = {
                "uuid": row["uuid"],
                "startTime": row.get("start_time", ""),
                "room": row.get("room", ""),
                "rank": rank,
                "scoreDelta": score - BASE_POINT_3,
                "finalScore": score,
                "dan": (row.get("dan") or "").strip(),
                "oppDan": float(row["opp_dan"]) if row.get("opp_dan") else None,
                "paipuUrl": row.get("paipu_url"),
                "pt": delta_point(
                    {"room": row.get("room"), "rank": rank, "scoreDelta": score - BASE_POINT_3},
                    *parts,
                    variant="3p",
                )
                if parts
                else None,
                "danStart": starting_point(*parts) if parts else None,
                "danMax": max_point(*parts) if parts else None,
            }
            out.append(game)

    scores = game_scores(out, "3p")
    for game in out:
        game["danScore"] = scores.get(game["uuid"])
    out.sort(key=lambda g: g["startTime"], reverse=True)
    return out


def _segments(games: list[dict]) -> list[dict]:
    """预计算段位阶梯。三麻不走前端重算：没有 Rating 筛选，段位分也不该被筛。"""
    out: list[dict] = []
    for seg in build_segments(games, "3p"):
        parts = dan_parts(seg["dan"])
        out.append(
            {
                "dan": seg["dan"],
                "label": seg["label"],
                "startPoint": seg["startPoint"],
                "segStart": starting_point(*parts) if parts else seg["startPoint"],
                "maxPoint": seg["maxPoint"],
                "dropPoint": seg["dropPoint"],
                "points": seg["points"],
                "dates": seg["dates"],
                "_uuids": seg.get("uuids") or [],
                "games": seg["games"],
                "rooms": seg["rooms"],
                "endPoint": seg["endPoint"],
            }
        )
    return out


def _pick_default_room(rooms: dict[str, dict], games: list[dict]) -> str:
    """优先取最近一局所在的南场房间（升段后旧房间历史总场次可能仍比新房间多），无清单时按总场次兜底。"""
    if games:
        ordered = sorted(games, key=lambda g: g.get("startTime") or "", reverse=True)
        for g in ordered:
            r = g.get("room")
            if r in rooms and not str(r).endswith(" East"):
                return r
        for g in ordered:
            r = g.get("room")
            if r in rooms:
                return r
    return max(rooms.items(), key=lambda kv: kv[1]["count"])[0]


def _align_tail(
    segments: list[dict],
    target: float | None,
    games: list[dict] | None = None,
) -> float | None:
    """把最后一段的末端对齐到牌谱屋聚合值，残差按段内局数匀摊。

    逐局 pt 是按公式反推的，个别局会差几分；不清零的话，走势图末端和同一页
    「当前段位刻度」上的聚合分会对不上，两个数摆在一起就是自相矛盾。这里以
    牌谱屋为准（它是官方口径），只调整形状不改结论：段起点不动，末端精确等于
    聚合值，中间点最多被挪「残差 ÷ 局数」。
    """
    if not segments or target is None:
        return None
    last = segments[-1]
    points = last["points"]
    n = len(points) - 1
    if n <= 0:
        return None
    drift = round(target - points[-1], 1)
    if abs(drift) < 0.5:
        return 0.0
    step = drift / n
    last["points"] = [points[0]] + [round(points[i] + step * i, 1) for i in range(1, n + 1)]
    last["endPoint"] = last["points"][-1]
    if games and last.get("_uuids"):
        updated = {
            uid: last["points"][i]
            for i, uid in enumerate(last["_uuids"])
            if i > 0 and uid and i < len(last["points"])
        }
        for g in games:
            if g.get("uuid") in updated:
                g["danScore"] = updated[g["uuid"]]
    return drift


def build(
    player_id: int,
    out: Path | None = None,
    modes: tuple[str, ...] = ("21", "22", "23", "24", "25", "26"),
    data_dir: Path | None = None,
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

    games = load_games((data_dir or ROOT / "data" / str(player_id)) / "paipu_list_3p.csv")
    segments = _segments(games) if games else []

    # 清单与聚合对账：两边局数不一致，说明列表没抓全（虚拟表格漏行），
    # 这时走势图会少一段，宁可在终端喊一声，也不要静默出一张缺口的图。
    if games:
        for room, agg in rooms.items():
            got = sum(1 for g in games if g["room"] == room)
            if got != agg["count"]:
                print(f"  ⚠ {ROOM_CN.get(room, room)}：清单 {got} 局，聚合接口 {agg['count']} 局", flush=True)

        tail_room = games[0]["room"]
        target = (rooms.get(tail_room, {}).get("level") or {}).get("score")
        if (drift := _align_tail(segments, target, games=games)) is not None and abs(drift) >= 0.5:
            print(
                f"  末端对齐：推算 {round(segments[-1]['endPoint'] - drift)} → 聚合 {target}"
                f"（残差 {drift:+.0f} 分摊到 {segments[-1]['games']} 局）",
                flush=True,
            )
    for seg in segments:
        seg.pop("_uuids", None)

    total = sum(r["count"] for r in rooms.values())
    default = _pick_default_room(rooms, games)
    latest = segments[-1] if segments else None
    baseline = None
    bl_path = WEB_DIR / "data" / "baseline.json"
    if bl_path.exists():
        try:
            raw_bl = json.loads(bl_path.read_text(encoding="utf-8"))
            if raw_bl.get("rooms3p"):
                baseline = {
                    "fetchedAt": raw_bl.get("fetchedAt"),
                    "rooms": raw_bl["rooms3p"],
                }
        except (OSError, ValueError):
            baseline = None

    data = {
        "variant": "3p",
        "player": {"name": nickname or str(player_id), "sapkId": player_id},
        # 逐局清单随数据集一起发：前端按房间筛选后要重算阶梯，
        # 否则选了「三金南」而走势仍画全部房间，刻度与曲线会给出两个分。
        "games": games,
        "stats": {
            "total": total,
            "analyzed": 0,
            "lastGame": games[0]["startTime"] if games else None,
            "played": len(games),
        },
        "rooms": rooms,
        "defaultRoom": default,
        "baseline": baseline,
        "rankPoints": {
            "constants": {
                "rankDelta": RANK_DELTA_3,
                "modeDelta": MODE_DELTA_3,
                "penalty": PENALTY_3,
                "maxPoints": MAX_POINTS,
                "levelNames": LEVEL_NAMES,
                # 前端按筛选重算阶梯时要 *Ex3 → 杰3 的映射，缺了会在 danLabel 里抛错
                "danMajor": DAN_MAJOR,
                # 段位 → 主场房间：杰只能打三金，豪/圣只能打三玉。没有它前端只能按
                # 「局数最多的房间」猜，升到豪1 之后会拿三金南那批局去算豪1
                "levelRoom": LEVEL_ROOM,
                "levelFloor": LEVEL_FLOOR,
                "kontenDelta": KONTEN_DELTA_3,
                "basePoint": BASE_POINT_3,
                "variant": "3p",
            },
            "segments": segments,
            "latestDan": latest["dan"] if latest else None,
            "latestDanLabel": latest["label"] if latest else None,
            "mainRoom": default,
            "scope": f"逐局清单 {len(games)} 局",
        },
        "capabilities": ["overview", "rank", "rooms"] + (["trend"] if segments else []),
        "importedAt": datetime.now().isoformat(timespec="seconds"),
    }

    target = out or (WEB_DIR / "data" / f"dataset-3p-{player_id}.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return target


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m majoul three",
        description="抓三麻数据，生成 dataset-3p-<ID>.json（聚合 + 逐局清单带来的走势）",
    )
    ap.add_argument("--player-id", type=int, required=True)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help="逐局清单所在目录，省略时用 data/<ID>；清单要先跑 crawl --modes 22,24",
    )
    args = ap.parse_args(argv)

    path = build(args.player_id, args.out, data_dir=args.data_dir)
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
