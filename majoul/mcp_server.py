"""雀魂对局分析台本地 MCP 服务（stdio）。

设计原则：
- 通用零硬编码：不写死任何玩家 ID、昵称或密钥，运行时从本地 ``web/data/default.json``
  与 ``.env`` 动态解析唯一默认主号，所有查询与同步操作严格限定在该主号范围内。
- 隐私隔离：异步同步任务的状态与日志写入 ``build/mcp_jobs/``（已在 ``.gitignore`` 中），
  工具返回值与日志尾行均自动脱敏，绝不回传任何 API Key。
- 长任务异步化：``start_sync`` 后台拉起子进程并立即返回 ``job_id``，配合
  ``get_sync_status`` 提供阶段进度、真实 CSV 计数、心跳卡死检测与错误分类反馈。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import subprocess
import sys
import time
import uuid as uuid_lib
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

from . import __version__, audit, batch, crawl, dataset, datasets, report, selfcheck, sync, three
from .captcha import CaptchaError, YesCaptcha
from .config import DATA_ROOT, ENV_FILE, REPORT_FILE, ROOT, WEB_DIR, Settings, read_dotenv

JOBS_DIR = ROOT / "build" / "mcp_jobs"
LOCK_FILE = JOBS_DIR / "active.lock"
STALL_THRESHOLD_SEC = 180
EST_COST_POINTS_PER_GAME = 30.0  # YesCaptcha 1000 点 = ¥1，30 点 ≈ ¥0.03/局

ROOM_ALIAS_MAP: dict[str, set[str]] = {
    "throne": {"Throne"},
    "王座": {"Throne"},
    "王座间": {"Throne"},
    "王座南": {"Throne"},
    "throne east": {"Throne East"},
    "王座东": {"Throne East"},
    "王座间（东）": {"Throne East"},
    "王座间(东)": {"Throne East"},
    "jade": {"Jade"},
    "玉": {"Jade"},
    "玉之间": {"Jade"},
    "玉南": {"Jade"},
    "jade east": {"Jade East"},
    "玉东": {"Jade East"},
    "玉之间（东）": {"Jade East"},
    "玉之间(东)": {"Jade East"},
    "gold": {"Gold"},
    "金": {"Gold"},
    "金之间": {"Gold"},
    "金南": {"Gold"},
    "gold east": {"Gold East"},
    "金东": {"Gold East"},
    "金之间（东）": {"Gold East"},
    "金之间(东)": {"Gold East"},
    "south": {"Throne", "Jade", "Gold"},
    "半庄": {"Throne", "Jade", "Gold"},
    "南场": {"Throne", "Jade", "Gold"},
    "east": {"Throne East", "Jade East", "Gold East"},
    "东风": {"Throne East", "Jade East", "Gold East"},
    "东场": {"Throne East", "Jade East", "Gold East"},
}

SKILL_LABELS = {
    "heqie": "何切",
    "furo": "副露",
    "riichi": "立直",
    "defense": "防守",
}

_STEP_RE = re.compile(r"====\s*\[(\d+)/(\d+)\]\s*(.+?)\s*====")
_ROUND_RE = re.compile(r"第\s*(\d+)\s*(?:/\s*(\d+)\s*)?轮")


@dataclass(frozen=True)
class PrimaryContext:
    player_id: int | None
    player_name: str
    data_dir: Path
    dataset_4p: Path
    dataset_3p: Path
    web_dir: Path
    env_file: Path


# ── 主号解析与脱敏 ───────────────────────────────────────────────

def resolve_primary_context(
    *,
    web_dir: Path = WEB_DIR,
    data_root: Path = DATA_ROOT,
    env_file: Path = ENV_FILE,
) -> PrimaryContext:
    """从本地 ``web/data/default.json`` 与 ``.env`` 解析唯一默认主号。"""
    defaults = datasets._defaults(web_dir)
    ds4_path = web_dir / "data" / defaults["4p"]
    ds3_path = web_dir / "data" / defaults["3p"]

    player_id: int | None = None
    player_name = ""

    if ds4_path.exists():
        try:
            raw = json.loads(ds4_path.read_text(encoding="utf-8"))
            player = raw.get("player") or {}
            if player.get("sapkId"):
                player_id = int(player["sapkId"])
            if player.get("name"):
                player_name = str(player["name"])
        except (OSError, ValueError, TypeError):
            pass

    dotenv = read_dotenv(env_file)
    if player_id is None:
        raw_id = os.environ.get("SAPK_PLAYER_ID") or dotenv.get("SAPK_PLAYER_ID")
        if raw_id and str(raw_id).strip().isdigit():
            player_id = int(str(raw_id).strip())

    if not player_name:
        player_name = (
            os.environ.get("SAPK_PLAYER_NAME")
            or dotenv.get("SAPK_PLAYER_NAME")
            or (str(player_id) if player_id is not None else "未配置")
        )

    if player_id is not None and (data_root / str(player_id)).exists():
        data_dir = data_root / str(player_id)
    elif player_id is not None:
        data_dir = data_root / str(player_id)
    else:
        data_dir = audit.default_data_dir()

    return PrimaryContext(
        player_id=player_id,
        player_name=player_name,
        data_dir=data_dir,
        dataset_4p=ds4_path,
        dataset_3p=ds3_path,
        web_dir=web_dir,
        env_file=env_file,
    )


def _captcha_key(env_file: Path = ENV_FILE) -> str:
    dotenv = read_dotenv(env_file)
    return (os.environ.get("YESCAPTCHA_KEY") or dotenv.get("YESCAPTCHA_KEY") or "").strip()


def redact_secrets(text: str, *, env_file: Path = ENV_FILE) -> str:
    """清除日志或报错中可能出现的敏感密钥。"""
    if not text:
        return text
    out = text
    key = _captcha_key(env_file)
    if key and len(key) >= 6:
        out = out.replace(key, "[REDACTED_KEY]")
    return out


# ── 数据加载与统一筛选 ───────────────────────────────────────────

def _load_dataset(ctx: PrimaryContext, variant: str = "4p") -> dict[str, Any]:
    v = (variant or "4p").strip().lower()
    if v not in ("4p", "3p"):
        raise ValueError(f"variant 必须是 '4p' 或 '3p'，收到: {variant!r}")
    path = ctx.dataset_4p if v == "4p" else ctx.dataset_3p
    if not path.exists():
        raise FileNotFoundError(f"找不到 {v} 数据集文件：{path.name}，请先运行同步生成。")
    return json.loads(path.read_text(encoding="utf-8"))


def _normalize_rooms(rooms: list[str] | None) -> set[str] | None:
    if not rooms:
        return None
    allowed: set[str] = set()
    for item in rooms:
        key = str(item or "").strip().lower()
        if not key:
            continue
        if key in ROOM_ALIAS_MAP:
            allowed |= ROOM_ALIAS_MAP[key]
        else:
            allowed.add(str(item).strip())
    return allowed or None


def _game_date_str(start_time: str | None) -> str:
    if not start_time:
        return ""
    return str(start_time).strip()[:10]


def filter_games(
    games: list[dict[str, Any]],
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    rooms: list[str] | None = None,
    ranks: list[int] | None = None,
    last_n_games: int | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """按时间范围、房间、顺位与近 N 局统一筛选（输入默认已按时间倒序）。"""
    room_set = _normalize_rooms(rooms)
    rank_set = {int(r) for r in ranks} if ranks else None
    d_from = date_from.strip()[:10] if date_from else None
    d_to = date_to.strip()[:10] if date_to else None

    out: list[dict[str, Any]] = []
    for g in games:
        gdate = _game_date_str(g.get("startTime"))
        if d_from and (not gdate or gdate < d_from):
            continue
        if d_to and (not gdate or gdate > d_to):
            continue
        if room_set and g.get("room") not in room_set:
            continue
        if rank_set is not None and g.get("rank") not in rank_set:
            continue
        out.append(g)

    # 确保按时间倒序后再截断 last_n_games
    out.sort(key=lambda g: g.get("startTime") or "", reverse=True)
    if last_n_games is not None and last_n_games > 0:
        out = out[: int(last_n_games)]

    applied = {
        "date_from": d_from,
        "date_to": d_to,
        "rooms": sorted(room_set) if room_set else None,
        "ranks": sorted(rank_set) if rank_set else None,
        "last_n_games": int(last_n_games) if last_n_games and last_n_games > 0 else None,
    }
    return out, applied


def _read_full_decisions(data_dir: Path) -> dict[str, list[dict[str, Any]]]:
    """直接读取 ``mortal_decisions.csv`` 中的全量偏离（不受网页 3 条截断限制）。"""
    path = data_dir / "mortal_decisions.csv"
    if not path.exists():
        return {}
    by_uuid: dict[str, list[dict[str, Any]]] = {}
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            uid = (row.get("uuid") or "").strip()
            if not uid:
                continue
            junme = dataset.to_int(row.get("junme"))
            if junme is not None and junme < 0:
                continue
            if not row.get("actual") and not row.get("expected"):
                continue
            by_uuid.setdefault(uid, []).append(
                {
                    "kyoku": row.get("kyoku") or "",
                    "honba": dataset.to_int(row.get("honba")) or 0,
                    "junme": junme,
                    "kind": (row.get("kind") or "").strip() or "heqie",
                    "kindLabel": SKILL_LABELS.get((row.get("kind") or "").strip(), "何切"),
                    "tehai": row.get("tehai") or "",
                    "actual": row.get("actual") or "",
                    "expected": row.get("expected") or "",
                    "qLoss": dataset.to_float(row.get("q_loss")),
                    "confidence": dataset.to_float(row.get("confidence")),
                    "shanten": dataset.to_int(row.get("shanten")),
                }
            )
    return by_uuid


def _round_opt(val: float | None, digits: int = 3) -> float | None:
    if val is None or np.isnan(val):
        return None
    return round(float(val), digits)


def _pct(num_val: float, den_val: float, digits: int = 2) -> float | None:
    if not den_val:
        return None
    return round(100.0 * float(num_val) / float(den_val), digits)


def _sum_field(games: list[dict[str, Any]], key: str) -> float:
    return float(sum(g.get(key) or 0 for g in games if g.get(key) is not None))


# ── 核心业务实现（供 MCP 工具与单元测试直接调用）────────────────────

def impl_get_status(ctx: PrimaryContext) -> dict[str, Any]:
    info: dict[str, Any] = {
        "player": {"name": ctx.player_name, "sapkId": ctx.player_id},
        "datasets": {},
        "audit": None,
        "active_sync_job": _active_job_summary(),
    }

    for variant, path in (("4p", ctx.dataset_4p), ("3p", ctx.dataset_3p)):
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            st = raw.get("stats") or {}
            total = st.get("total", len(raw.get("games") or []))
            analyzed = st.get("analyzed", 0)
            info["datasets"][variant] = {
                "exists": True,
                "games": total,
                "analyzed": analyzed,
                "unscored": max(0, total - analyzed) if variant == "4p" else 0,
                "first_game": st.get("firstGame"),
                "last_game": st.get("lastGame"),
                "imported_at": raw.get("importedAt"),
                "latest_dan": (raw.get("rankPoints") or {}).get("latestDanLabel"),
            }
        else:
            info["datasets"][variant] = {"exists": False}

    if ctx.data_dir.exists() and (ctx.data_dir / "paipu_list.csv").exists() and ctx.dataset_4p.exists():
        rep = audit.audit(ctx.data_dir, ctx.dataset_4p)
        info["audit"] = {
            "ok": rep.ok,
            "errors": rep.errors[:10],
            "warns": rep.warns[:10],
            "facts": rep.facts,
        }
    return info


def impl_get_overview(
    ctx: PrimaryContext,
    *,
    variant: str = "4p",
    date_from: str | None = None,
    date_to: str | None = None,
    rooms: list[str] | None = None,
    ranks: list[int] | None = None,
    last_n_games: int | None = None,
) -> dict[str, Any]:
    raw = _load_dataset(ctx, variant)
    all_games = raw.get("games") or []
    filtered, applied = filter_games(
        all_games,
        date_from=date_from,
        date_to=date_to,
        rooms=rooms,
        ranks=ranks,
        last_n_games=last_n_games,
    )

    max_rank = 3 if variant == "3p" else 4
    n = len(filtered)
    rank_vals = [g["rank"] for g in filtered if g.get("rank") in range(1, max_rank + 1)]
    score_vals = [g["scoreDelta"] for g in filtered if g.get("scoreDelta") is not None]
    rank_dist = {}
    for r in range(1, max_rank + 1):
        cnt = sum(1 for x in rank_vals if x == r)
        rank_dist[str(r)] = {"count": cnt, "rate_pct": _pct(cnt, len(rank_vals))}

    summary: dict[str, Any] = {
        "games": n,
        "avg_rank": _round_opt(float(np.mean(rank_vals)), 3) if rank_vals else None,
        "rank_distribution": rank_dist,
        "avg_score_delta": _round_opt(float(np.mean(score_vals)), 1) if score_vals else None,
        "total_score_delta": int(sum(score_vals)) if score_vals else 0,
        "time_span": {
            "first": filtered[-1].get("startTime") if filtered else None,
            "last": filtered[0].get("startTime") if filtered else None,
        },
    }

    efficiency: dict[str, Any] | None = None
    if variant == "4p":
        ratings = [g["rating"] for g in filtered if g.get("rating") is not None]
        match_rates = [g["matchRate"] for g in filtered if g.get("matchRate") is not None]
        summary["analyzed"] = len(ratings)
        summary["median_rating"] = _round_opt(float(np.median(ratings)), 2) if ratings else None
        summary["mean_rating"] = _round_opt(float(np.mean(ratings)), 2) if ratings else None
        summary["mean_match_rate_pct"] = (
            _round_opt(float(np.mean(match_rates)), 2) if match_rates else None
        )

        kyoku = _sum_field(filtered, "kyoku")
        if kyoku > 0:
            agari = _sum_field(filtered, "agari")
            tsumo = _sum_field(filtered, "tsumo")
            houjuu = _sum_field(filtered, "houjuu")
            ryukyoku = _sum_field(filtered, "ryukyoku")
            reach = _sum_field(filtered, "reach")
            furo_hands = _sum_field(filtered, "furoHands")
            win_pts = _sum_field(filtered, "winPts")
            deal_pts = _sum_field(filtered, "dealPts")
            reach_agari = _sum_field(filtered, "reachAgari")
            reach_houjuu = _sum_field(filtered, "reachHoujuu")
            furo_agari = _sum_field(filtered, "furoAgari")
            furo_houjuu = _sum_field(filtered, "furoHoujuu")

            efficiency = {
                "kyoku": int(kyoku),
                "agari_rate_pct": _pct(agari, kyoku),
                "houjuu_rate_pct": _pct(houjuu, kyoku),
                "agari_houjuu_diff_pct": (
                    round((agari - houjuu) * 100.0 / kyoku, 2) if kyoku else None
                ),
                "tsumo_rate_of_agari_pct": _pct(tsumo, agari),
                "ryukyoku_rate_pct": _pct(ryukyoku, kyoku),
                "reach_rate_pct": _pct(reach, kyoku),
                "furo_rate_pct": _pct(furo_hands, kyoku),
                "avg_win_pts": _round_opt(win_pts / agari, 0) if agari else None,
                "avg_deal_pts": _round_opt(abs(deal_pts) / houjuu, 0) if houjuu else None,
                "net_pts_per_kyoku": _round_opt((win_pts - abs(deal_pts)) / kyoku, 1),
                "reach_agari_rate_pct": _pct(reach_agari, reach),
                "reach_houjuu_rate_pct": _pct(reach_houjuu, reach),
                "furo_agari_rate_pct": _pct(furo_agari, furo_hands),
                "furo_houjuu_rate_pct": _pct(furo_houjuu, furo_hands),
            }

    rp = raw.get("rankPoints") or {}
    rank_points_full = {
        "scope": "full_dataset",
        "latest_dan": rp.get("latestDan"),
        "latest_dan_label": rp.get("latestDanLabel"),
        "main_room": rp.get("mainRoom"),
        "stable": rp.get("stable"),
    }

    return {
        "player": {"name": ctx.player_name, "sapkId": ctx.player_id},
        "variant": variant,
        "total_games_in_dataset": len(all_games),
        "matched_games": n,
        "applied_filters": applied,
        "summary": summary,
        "efficiency": efficiency,
        "rank_points": rank_points_full,
    }


def impl_query_games(
    ctx: PrimaryContext,
    *,
    variant: str = "4p",
    date_from: str | None = None,
    date_to: str | None = None,
    rooms: list[str] | None = None,
    ranks: list[int] | None = None,
    min_rating: float | None = None,
    max_rating: float | None = None,
    sort_by: str = "time_desc",
    limit: int = 20,
) -> dict[str, Any]:
    raw = _load_dataset(ctx, variant)
    room_labels = raw.get("rooms") or dataset.ROOM_LABEL
    all_games = raw.get("games") or []
    filtered, applied = filter_games(
        all_games,
        date_from=date_from,
        date_to=date_to,
        rooms=rooms,
        ranks=ranks,
    )

    if min_rating is not None:
        filtered = [g for g in filtered if g.get("rating") is not None and g["rating"] >= min_rating]
    if max_rating is not None:
        filtered = [g for g in filtered if g.get("rating") is not None and g["rating"] <= max_rating]

    sort_key = (sort_by or "time_desc").strip().lower()
    if sort_key == "time_asc":
        filtered.sort(key=lambda g: g.get("startTime") or "")
    elif sort_key == "rating_asc":
        filtered.sort(key=lambda g: (g.get("rating") is None, g.get("rating") or 0.0))
    elif sort_key == "rating_desc":
        filtered.sort(key=lambda g: (g.get("rating") is None, -(g.get("rating") or 0.0)))
    elif sort_key == "score_asc":
        filtered.sort(key=lambda g: (g.get("scoreDelta") is None, g.get("scoreDelta") or 0))
    elif sort_key == "score_desc":
        filtered.sort(key=lambda g: (g.get("scoreDelta") is None, -(g.get("scoreDelta") or 0)))
    else:
        filtered.sort(key=lambda g: g.get("startTime") or "", reverse=True)

    capped = max(1, min(int(limit or 20), 100))
    items = []
    for g in filtered[:capped]:
        items.append(
            {
                "uuid": g.get("uuid"),
                "startTime": g.get("startTime"),
                "room": g.get("room"),
                "roomLabel": room_labels.get(g.get("room"), g.get("room")),
                "rank": g.get("rank"),
                "scoreDelta": g.get("scoreDelta"),
                "rating": g.get("rating"),
                "matchRate": g.get("matchRate"),
                "dan": g.get("dan"),
                "pt": g.get("pt"),
                "agari": g.get("agari"),
                "houjuu": g.get("houjuu"),
                "reach": g.get("reach"),
                "furoHands": g.get("furoHands"),
                "paipuUrl": g.get("paipuUrl"),
                "reportUrl": g.get("reportUrl"),
            }
        )

    applied["min_rating"] = min_rating
    applied["max_rating"] = max_rating
    applied["sort_by"] = sort_key
    return {
        "player": {"name": ctx.player_name, "sapkId": ctx.player_id},
        "variant": variant,
        "total_games_in_dataset": len(all_games),
        "matched_games": len(filtered),
        "returned": len(items),
        "applied_filters": applied,
        "games": items,
    }


def impl_get_game_review(
    ctx: PrimaryContext,
    *,
    uuid: str = "latest",
    kinds: list[str] | None = None,
    min_q_loss: float | None = None,
    limit: int = 30,
) -> dict[str, Any]:
    raw = _load_dataset(ctx, "4p")
    games = raw.get("games") or []
    scored = [g for g in games if g.get("rating") is not None]
    if not games:
        raise ValueError("当前主号暂无四麻对局数据。")

    target: dict[str, Any] | None = None
    selector = (uuid or "latest").strip()
    if selector == "latest":
        target = scored[0] if scored else games[0]
    elif selector == "worst_rating":
        if not scored:
            raise ValueError("暂无已评分的四麻对局。")
        target = min(scored, key=lambda g: g["rating"])
    elif selector == "best_rating":
        if not scored:
            raise ValueError("暂无已评分的四麻对局。")
        target = max(scored, key=lambda g: g["rating"])
    else:
        for g in games:
            if g.get("uuid") == selector:
                target = g
                break
        if target is None:
            raise ValueError(f"未在当前主号四麻数据中找到 uuid={selector}")

    full_map = _read_full_decisions(ctx.data_dir)
    devs = full_map.get(target["uuid"])
    source = "mortal_decisions.csv (full)"
    if devs is None:
        devs = target.get("decisions") or []
        source = "dataset.json (top3_fallback)"

    kind_set = {k.strip().lower() for k in kinds if k and k.strip()} if kinds else None
    filtered_devs = []
    for d in devs:
        k = (d.get("kind") or "heqie").strip().lower()
        if kind_set and k not in kind_set:
            continue
        ql = d.get("qLoss")
        if min_q_loss is not None and (ql is None or ql < min_q_loss):
            continue
        filtered_devs.append(d)

    filtered_devs.sort(
        key=lambda d: (
            -(d["qLoss"] if d.get("qLoss") is not None else -1.0),
            -(d.get("confidence") or 0.0),
        )
    )
    capped = max(1, min(int(limit or 30), 100))
    room_labels = raw.get("rooms") or dataset.ROOM_LABEL

    return {
        "player": {"name": ctx.player_name, "sapkId": ctx.player_id},
        "source": source,
        "game": {
            "uuid": target.get("uuid"),
            "startTime": target.get("startTime"),
            "room": target.get("room"),
            "roomLabel": room_labels.get(target.get("room"), target.get("room")),
            "rank": target.get("rank"),
            "scoreDelta": target.get("scoreDelta"),
            "rating": target.get("rating"),
            "matchRate": target.get("matchRate"),
            "matches": target.get("matches"),
            "total_decisions": target.get("total"),
            "dan": target.get("dan"),
            "pt": target.get("pt"),
            "skills": target.get("skills"),
            "paipuUrl": target.get("paipuUrl"),
            "reportUrl": target.get("reportUrl"),
        },
        "total_deviations": len(filtered_devs),
        "returned": min(len(filtered_devs), capped),
        "deviations": filtered_devs[:capped],
    }


def impl_get_top_blunders(
    ctx: PrimaryContext,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    rooms: list[str] | None = None,
    ranks: list[int] | None = None,
    last_n_games: int | None = None,
    kinds: list[str] | None = None,
    junme_min: int | None = None,
    junme_max: int | None = None,
    limit: int = 15,
) -> dict[str, Any]:
    raw = _load_dataset(ctx, "4p")
    all_games = raw.get("games") or []
    filtered, applied = filter_games(
        all_games,
        date_from=date_from,
        date_to=date_to,
        rooms=rooms,
        ranks=ranks,
        last_n_games=last_n_games,
    )
    game_by_uuid = {g["uuid"]: g for g in filtered if g.get("uuid")}
    full_map = _read_full_decisions(ctx.data_dir)
    kind_set = {k.strip().lower() for k in kinds if k and k.strip()} if kinds else None
    room_labels = raw.get("rooms") or dataset.ROOM_LABEL

    pool: list[dict[str, Any]] = []
    for uid, g in game_by_uuid.items():
        devs = full_map.get(uid)
        if devs is None:
            devs = g.get("decisions") or []
        for d in devs:
            k = (d.get("kind") or "heqie").strip().lower()
            if kind_set and k not in kind_set:
                continue
            jm = d.get("junme")
            if junme_min is not None and (jm is None or jm < junme_min):
                continue
            if junme_max is not None and (jm is None or jm > junme_max):
                continue
            pool.append(
                {
                    "uuid": uid,
                    "startTime": g.get("startTime"),
                    "roomLabel": room_labels.get(g.get("room"), g.get("room")),
                    "rank": g.get("rank"),
                    "rating": g.get("rating"),
                    "reportUrl": g.get("reportUrl"),
                    **d,
                }
            )

    pool.sort(
        key=lambda d: (
            -(d["qLoss"] if d.get("qLoss") is not None else -1.0),
            -(d.get("confidence") or 0.0),
        )
    )
    capped = max(1, min(int(limit or 15), 50))
    applied["kinds"] = sorted(kind_set) if kind_set else None
    applied["junme_min"] = junme_min
    applied["junme_max"] = junme_max

    return {
        "player": {"name": ctx.player_name, "sapkId": ctx.player_id},
        "matched_games": len(filtered),
        "total_matching_deviations": len(pool),
        "returned": min(len(pool), capped),
        "applied_filters": applied,
        "blunders": pool[:capped],
    }


def impl_get_diagnosis(
    ctx: PrimaryContext,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    rooms: list[str] | None = None,
    ranks: list[int] | None = None,
    last_n_games: int | None = None,
) -> dict[str, Any]:
    raw = _load_dataset(ctx, "4p")
    all_games = raw.get("games") or []
    filtered, applied = filter_games(
        all_games,
        date_from=date_from,
        date_to=date_to,
        rooms=rooms,
        ranks=ranks,
        last_n_games=last_n_games,
    )

    # 1. 四维决策画像
    skill_totals: dict[str, list[float]] = {
        k: [0.0, 0.0, 0.0] for k in ("heqie", "furo", "riichi", "defense")
    }
    for g in filtered:
        sk = g.get("skills") or {}
        for k, vals in sk.items():
            if k in skill_totals and isinstance(vals, list) and len(vals) >= 3:
                skill_totals[k][0] += float(vals[0] or 0)
                skill_totals[k][1] += float(vals[1] or 0)
                skill_totals[k][2] += float(vals[2] or 0)

    skills_summary: dict[str, Any] = {}
    weakest_kind: str | None = None
    worst_avg_qloss = -1.0
    for k, (dec_cnt, match_cnt, qloss_sum) in skill_totals.items():
        avg_ql = round(qloss_sum / dec_cnt, 4) if dec_cnt > 0 else None
        skills_summary[k] = {
            "label": SKILL_LABELS[k],
            "decisions": int(dec_cnt),
            "matches": int(match_cnt),
            "match_rate_pct": _pct(match_cnt, dec_cnt),
            "avg_q_loss": avg_ql,
            "total_q_loss": round(qloss_sum, 3),
        }
        if avg_ql is not None and dec_cnt >= 10 and avg_ql > worst_avg_qloss:
            worst_avg_qloss = avg_ql
            weakest_kind = k

    # 2. 巡目偏离分布（早 1-6 / 中 7-12 / 晚 13+）
    buckets = {
        "early_1_6": [0, 0],
        "mid_7_12": [0, 0],
        "late_13_plus": [0, 0],
    }
    for g in filtered:
        for row in g.get("junme") or []:
            if not isinstance(row, list) or len(row) < 3:
                continue
            jm, decs, devs = int(row[0]), int(row[1]), int(row[2])
            if jm <= 6:
                b = "early_1_6"
            elif jm <= 12:
                b = "mid_7_12"
            else:
                b = "late_13_plus"
            buckets[b][0] += decs
            buckets[b][1] += devs

    junme_summary = {
        name: {
            "decisions": vals[0],
            "deviations": vals[1],
            "deviation_rate_pct": _pct(vals[1], vals[0]),
        }
        for name, vals in buckets.items()
    }

    # 3. 过程 × 结果背离（高 Rating 吃四 / 低 Rating 吃一）
    scored = [g for g in filtered if g.get("rating") is not None and g.get("rank") in (1, 2, 3, 4)]
    divergence: dict[str, Any] = {"scored_games": len(scored)}
    if scored:
        med = float(np.median([g["rating"] for g in scored]))
        unlucky = [g for g in scored if g["rank"] == 4 and g["rating"] >= med]
        lucky = [g for g in scored if g["rank"] == 1 and g["rating"] < med]
        divergence.update(
            {
                "median_rating": round(med, 2),
                "high_rating_4th_count": len(unlucky),
                "low_rating_1st_count": len(lucky),
                "top_unlucky_games": [
                    {
                        "uuid": g["uuid"],
                        "startTime": g.get("startTime"),
                        "rating": g.get("rating"),
                        "scoreDelta": g.get("scoreDelta"),
                    }
                    for g in sorted(unlucky, key=lambda x: -x["rating"])[:3]
                ],
            }
        )

    # 4. 复用 selfcheck 自查结论
    sc_report = selfcheck.for_dataset(filtered) if filtered else None

    return {
        "player": {"name": ctx.player_name, "sapkId": ctx.player_id},
        "total_games_in_dataset": len(all_games),
        "matched_games": len(filtered),
        "applied_filters": applied,
        "weakest_dimension": (
            {"kind": weakest_kind, "label": SKILL_LABELS[weakest_kind]} if weakest_kind else None
        ),
        "skills": skills_summary,
        "junme_deviation": junme_summary,
        "process_vs_result": divergence,
        "selfcheck": sc_report,
    }


# ── 异步同步任务管理（防超时 + 精准进度 + 故障分类）────────────────

def _is_pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes

            kernel32 = ctypes.windll.kernel32
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return exit_code.value == STILL_ACTIVE
                return False
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _kill_process_tree(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        res = subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            text=True,
            check=False,
        )
        return res.returncode == 0
    try:
        os.kill(pid, 15)
        return True
    except OSError:
        return False


def _read_lock() -> dict[str, Any] | None:
    if not LOCK_FILE.exists():
        return None
    try:
        data = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    pid = int(data.get("pid") or 0)
    if _is_pid_alive(pid):
        return data
    LOCK_FILE.unlink(missing_ok=True)
    return None


def _active_job_summary() -> dict[str, Any] | None:
    lock = _read_lock()
    if not lock:
        return None
    return {
        "job_id": lock.get("job_id"),
        "mode": lock.get("mode"),
        "started_at": lock.get("started_at"),
    }


def diagnose_sync_log(log_text: str, exit_code: int | None, missing_count: int) -> dict[str, Any]:
    """从同步日志与退出码提炼结构化进度与故障归因。"""
    step_index = 0
    step_total = 0
    step_title = "准备中"
    retry_round: int | None = None

    for line in log_text.splitlines():
        m = _STEP_RE.search(line)
        if m:
            step_index = int(m.group(1))
            step_total = int(m.group(2))
            step_title = m.group(3).strip()
        rm = _ROUND_RE.search(line)
        if rm:
            retry_round = int(rm.group(1))

    issues: list[dict[str, str]] = []
    lower = log_text.lower()
    if "error_zero_balance" in lower or "zero_balance" in lower:
        issues.append(
            {
                "category": "captcha_balance",
                "message": "YesCaptcha 余额不足，无法继续自动过验证码。",
                "suggestion": "请先为 YesCaptcha 充值后再执行 score_only 补跑。",
            }
        )
    if "缺少 yescaptcha_key" in lower:
        issues.append(
            {
                "category": "missing_key",
                "message": "未配置 YESCAPTCHA_KEY，无法自动跑 Mortal 评分。",
                "suggestion": "请在本地 .env 中填入 YESCAPTCHA_KEY。",
            }
        )
    if "captchaerror" in lower or "invalid captcha" in lower or "解算超时" in log_text:
        issues.append(
            {
                "category": "captcha_failed",
                "message": "部分对局验证码解算失败或超时。",
                "suggestion": "已跑完的对局已安全落盘，稍后可用 mode='score_only' 只补失败局。",
            }
        )
    if "webdriverexception" in lower or "sessionnotcreatedexception" in lower or "chromedriver" in lower:
        issues.append(
            {
                "category": "browser_driver",
                "message": "Selenium / 浏览器驱动启动异常。",
                "suggestion": "检查本机 Chrome/Edge 是否被占用或版本不匹配。",
            }
        )
    if re.search(
        r"(?:http\s*[:/]?\s*(?:403|429)|status[_\s:=]+(?:403|429)|"
        r"\b(?:403\s+forbidden|429\s+too\s+many|too\s+many\s+requests)\b|"
        r"返回\s*(?:http\s*)?(?:403|429))",
        lower,
    ):
        issues.append(
            {
                "category": "rate_limit",
                "message": "牌谱屋或 mjai 接口触发限流/风控（403/429）。",
                "suggestion": "建议降低并发（workers=1 或 2），等待数分钟后再补跑。",
            }
        )
    if "sslerror" in lower or "ssleoferror" in lower or "unexpected_eof_while_reading" in lower:
        issues.append(
            {
                "category": "network_ssl",
                "message": "请求外部接口时出现 SSL/代理连接抖动（SSLEOFError）。",
                "suggestion": "通常是代理节点瞬时断连所致，重跑增量同步即可自动续上。",
            }
        )

    if exit_code is None:
        status = "running"
    elif exit_code == 0 and missing_count == 0:
        status = "completed"
    elif exit_code in (0, 2) and missing_count > 0:
        status = "completed_with_warnings"
        issues.append(
            {
                "category": "partial_missing",
                "message": f"仍有 {missing_count} 局未拿到 Mortal 评分（其余数据与报表已更新）。",
                "suggestion": "稍后调用 start_sync(mode='score_only') 只补这几局即可，不会重复跑已评对局。",
            }
        )
    else:
        status = "failed"
        if not issues:
            issues.append(
                {
                    "category": "unknown_error",
                    "message": f"同步进程异常退出（exit_code={exit_code}）。",
                    "suggestion": "查看 log_tail 定位具体报错行。",
                }
            )

    return {
        "status": status,
        "step_index": step_index,
        "step_total": step_total,
        "step_title": step_title,
        "retry_round": retry_round,
        "issues": issues,
    }


def impl_preview_sync(ctx: PrimaryContext, *, include_3p: bool = True) -> dict[str, Any]:
    if ctx.player_id is None:
        raise ValueError("未在本地 default.json 或 .env 中检测到主号 ID。")

    paipu_4p = batch.read_rows(ctx.data_dir / "paipu_list.csv")
    done_4p = batch.done_uuids(ctx.data_dir)
    local_unscored = [r for r in paipu_4p if r["uuid"] not in done_4p]

    inc_4p = sync.discover_modes(ctx.player_id, ctx.data_dir, "4p")
    inc_3p = sync.discover_modes(ctx.player_id, ctx.data_dir, "3p") if include_3p else []

    balance_info: dict[str, Any] = {"configured": False}
    key = _captcha_key(ctx.env_file)
    if key:
        balance_info["configured"] = True
        try:
            pts = YesCaptcha(key).balance()
            balance_info["balance_points"] = round(pts, 1)
            balance_info["balance_rmb"] = round(pts / 1000.0, 2)
            balance_info["est_remaining_games"] = int(pts // EST_COST_POINTS_PER_GAME)
        except CaptchaError as exc:
            balance_info["error"] = redact_secrets(str(exc), env_file=ctx.env_file)

    est_local_rmb = round(len(local_unscored) * (EST_COST_POINTS_PER_GAME / 1000.0), 2)
    return {
        "player": {"name": ctx.player_name, "sapkId": ctx.player_id},
        "local_4p_total": len(paipu_4p),
        "local_4p_scored": len(done_4p),
        "local_4p_unscored": len(local_unscored),
        "remote_incremental_modes_4p": inc_4p,
        "remote_incremental_modes_3p": inc_3p if include_3p else None,
        "cost_estimate": {
            "per_game_rmb": 0.03,
            "local_unscored_rmb": est_local_rmb,
            "note": "若远端 4p 有新增模式，实际费用还需加上本次新抓取的四麻半庄局数。",
        },
        "yescaptcha": balance_info,
        "active_sync_job": _active_job_summary(),
    }


def _run_job_entrypoint(args: argparse.Namespace) -> int:
    """内部子进程入口：执行 crawl_only / rebuild_only / full / score_only 并写回退出码。"""
    ctx = resolve_primary_context()
    if ctx.player_id is None:
        print("错误：未检测到主号 ID。", flush=True)
        return 1

    meta_path = JOBS_DIR / f"{args.job_id}.json"
    exit_code = 1
    try:
        settings = Settings.load(
            player_id=ctx.player_id,
            player_name=ctx.player_name,
            data_dir=ctx.data_dir,
        )
        mode = args.mode
        if mode == "full":
            exit_code = sync.run(
                settings,
                do_crawl=True,
                do_report=True,
                auto_modes=True,
                with_3p=bool(args.with_3p),
                workers=args.workers,
                rounds=args.rounds,
                limit=args.limit,
                out=ctx.dataset_4p,
                report_out=REPORT_FILE,
            )
        elif mode == "score_only":
            exit_code = sync.run(
                settings,
                do_crawl=False,
                do_report=True,
                auto_modes=False,
                with_3p=bool(args.with_3p),
                workers=args.workers,
                rounds=args.rounds,
                limit=args.limit,
                out=ctx.dataset_4p,
                report_out=REPORT_FILE,
            )
        elif mode == "crawl_only":
            total_steps = 2 if args.with_3p else 1
            print(f"\n==== [1/{total_steps}] 探测并抓取四麻新牌谱 ====", flush=True)
            inc4 = sync.discover_modes(ctx.player_id, ctx.data_dir, "4p")
            if inc4:
                print(f"  增量模式（四麻）：{','.join(inc4)}", flush=True)
                from dataclasses import replace

                crawl.run(replace(settings, modes=tuple(inc4)))
            else:
                print("  四麻无新增对局，跳过抓取", flush=True)
            if args.with_3p:
                print(f"\n==== [2/{total_steps}] 探测并同步三麻数据 ====", flush=True)
                inc3 = sync.discover_modes(ctx.player_id, ctx.data_dir, "3p")
                if inc3:
                    from dataclasses import replace

                    crawl.run(replace(settings, modes=tuple(inc3)))
                three.build(ctx.player_id, data_dir=ctx.data_dir)
                datasets.write(ctx.web_dir)
            exit_code = 0
        elif mode == "rebuild_only":
            total_steps = 4 if args.with_3p else 3
            print(f"\n==== [1/{total_steps}] 回填牌效率与逐手偏离 ====", flush=True)
            sync._backfill(ctx.data_dir, workers=args.workers)
            print(f"\n==== [2/{total_steps}] 生成 dataset 与索引 ====", flush=True)
            built = dataset.run(settings, out=ctx.dataset_4p, print_check=False)
            if args.with_3p:
                print(f"\n==== [3/{total_steps}] 重建三麻数据集 ====", flush=True)
                three.build(ctx.player_id, data_dir=ctx.data_dir)
            datasets.write(ctx.web_dir)
            print(f"\n==== [{total_steps}/{total_steps}] 打包 report.html 与对账 ====", flush=True)
            report.build(built, REPORT_FILE)
            rep = audit.audit(ctx.data_dir, built)
            print("\n" + rep.text(), flush=True)
            exit_code = 0 if rep.ok else 3
        else:
            print(f"未知同步模式：{mode}", flush=True)
            exit_code = 2
    except SystemExit as exc:
        if isinstance(exc.code, int):
            exit_code = exc.code
        else:
            print(str(exc.code), flush=True)
            exit_code = 1
    except Exception as exc:
        print(f"同步异常：{type(exc).__name__}: {exc}", flush=True)
        exit_code = 1
    finally:
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                meta["exit_code"] = exit_code
                meta["finished_at"] = datetime.now().isoformat(timespec="seconds")
                meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError:
                pass
        if LOCK_FILE.exists():
            try:
                lock = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
                if lock.get("job_id") == args.job_id:
                    LOCK_FILE.unlink(missing_ok=True)
            except OSError:
                pass
    return exit_code


def impl_start_sync(
    ctx: PrimaryContext,
    *,
    mode: str = "full",
    include_3p: bool = True,
    workers: int = batch.AUTO_WORKERS,
    rounds: int = 3,
    limit: int = 0,
) -> dict[str, Any]:
    if ctx.player_id is None:
        raise ValueError("未在本地 default.json 或 .env 中检测到主号 ID。")

    valid_modes = {"full", "crawl_only", "score_only", "rebuild_only"}
    m = (mode or "full").strip().lower()
    if m not in valid_modes:
        raise ValueError(f"mode 必须是 {sorted(valid_modes)} 之一，收到: {mode!r}")

    active = _read_lock()
    if active:
        return {
            "started": False,
            "reason": "已有同步任务正在运行，为避免重复扣费与浏览器冲突，已阻止并发启动。",
            "active_job": active,
        }

    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    job_id = f"sync-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid_lib.uuid4().hex[:6]}"
    log_path = JOBS_DIR / f"{job_id}.log"
    meta_path = JOBS_DIR / f"{job_id}.json"

    raw_workers = batch.AUTO_WORKERS if workers is None else int(workers)
    safe_workers = (
        batch.AUTO_WORKERS
        if raw_workers <= 0
        else max(1, min(raw_workers, batch.effective_max_workers()))
    )
    workers_mode = "auto" if safe_workers == 0 else "manual"
    safe_rounds = max(1, min(int(rounds or 3), 5))
    safe_limit = max(0, int(limit or 0))

    base_paipu = len(batch.read_rows(ctx.data_dir / "paipu_list.csv"))
    base_done = len(batch.done_uuids(ctx.data_dir))

    cmd = [
        sys.executable,
        "-u",
        "-m",
        "majoul.mcp_server",
        "--run-job",
        "--job-id",
        job_id,
        "--mode",
        m,
        "--workers",
        str(safe_workers),
        "--rounds",
        str(safe_rounds),
        "--limit",
        str(safe_limit),
    ]
    if include_3p:
        cmd.append("--with-3p")

    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"

    log_handle = log_path.open("w", encoding="utf-8")
    creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            env=env,
            creationflags=creationflags,
        )
    finally:
        log_handle.close()

    meta = {
        "job_id": job_id,
        "pid": proc.pid,
        "mode": m,
        "include_3p": bool(include_3p),
        "workers": safe_workers,
        "workers_mode": workers_mode,
        "rounds": safe_rounds,
        "limit": safe_limit,
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "started_ts": time.time(),
        "baseline_paipu_4p": base_paipu,
        "baseline_scored_4p": base_done,
        "exit_code": None,
        "finished_at": None,
        "cancelled": False,
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    LOCK_FILE.write_text(
        json.dumps(
            {"job_id": job_id, "pid": proc.pid, "mode": m, "started_at": meta["started_at"]},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    return {
        "started": True,
        "job_id": job_id,
        "mode": m,
        "workers": safe_workers,
        "workers_mode": workers_mode,
        "baseline": {"paipu_4p": base_paipu, "scored_4p": base_done},
        "message": "同步任务已在后台启动，请使用 get_sync_status 查询实时进度。",
    }


def _find_latest_job_id() -> str | None:
    if not JOBS_DIR.exists():
        return None
    files = sorted(JOBS_DIR.glob("sync-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0].stem if files else None


def impl_get_sync_status(
    ctx: PrimaryContext,
    *,
    job_id: str | None = None,
    cancel: bool = False,
    tail_lines: int = 25,
) -> dict[str, Any]:
    target_id = (job_id or "").strip() or _find_latest_job_id()
    if not target_id:
        return {"found": False, "message": "本地尚无同步任务记录。"}

    meta_path = JOBS_DIR / f"{target_id}.json"
    log_path = JOBS_DIR / f"{target_id}.log"
    if not meta_path.exists():
        return {"found": False, "job_id": target_id, "message": f"找不到任务记录：{target_id}"}

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    pid = int(meta.get("pid") or 0)
    alive = _is_pid_alive(pid) and meta.get("exit_code") is None and not meta.get("cancelled")

    if cancel and alive:
        _kill_process_tree(pid)
        meta["cancelled"] = True
        meta["finished_at"] = datetime.now().isoformat(timespec="seconds")
        meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        if LOCK_FILE.exists():
            try:
                lock = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
                if lock.get("job_id") == target_id:
                    LOCK_FILE.unlink(missing_ok=True)
            except OSError:
                pass
        alive = False

    log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
    safe_log = redact_secrets(log_text, env_file=ctx.env_file)

    cur_paipu = len(batch.read_rows(ctx.data_dir / "paipu_list.csv"))
    cur_done = len(batch.done_uuids(ctx.data_dir))
    missing_now = max(0, cur_paipu - cur_done)

    exit_code = meta.get("exit_code")
    if meta.get("cancelled"):
        diag = {
            "status": "cancelled",
            "step_index": 0,
            "step_total": 0,
            "step_title": "已手动中止",
            "retry_round": None,
            "issues": [],
        }
    elif alive:
        diag = diagnose_sync_log(safe_log, None, missing_now)
    else:
        # 进程已退出但 meta 未写回 exit_code（例如被外部强杀）
        effective_code = exit_code if exit_code is not None else -1
        diag = diagnose_sync_log(safe_log, effective_code, missing_now)

    elapsed_sec = round(
        (
            datetime.fromisoformat(meta["finished_at"]).timestamp()
            if meta.get("finished_at")
            else time.time()
        )
        - float(meta.get("started_ts") or time.time()),
        1,
    )

    sec_since_log: float | None = None
    stalled = False
    if log_path.exists():
        sec_since_log = round(max(0.0, time.time() - log_path.stat().st_mtime), 1)
        if alive and sec_since_log >= STALL_THRESHOLD_SEC:
            stalled = True

    lines = safe_log.splitlines()
    n_tail = max(5, min(int(tail_lines or 25), 80))

    audit_summary = None
    if not alive and not meta.get("cancelled") and ctx.dataset_4p.exists():
        rep = audit.audit(ctx.data_dir, ctx.dataset_4p)
        audit_summary = {
            "ok": rep.ok,
            "errors": rep.errors[:8],
            "warns": rep.warns[:8],
        }

    return {
        "found": True,
        "job_id": target_id,
        "mode": meta.get("mode"),
        "status": diag["status"],
        "alive": alive,
        "stalled": stalled,
        "seconds_since_last_log": sec_since_log,
        "elapsed_sec": max(0.0, elapsed_sec),
        "started_at": meta.get("started_at"),
        "finished_at": meta.get("finished_at"),
        "stage": {
            "index": diag["step_index"],
            "total": diag["step_total"],
            "title": diag["step_title"],
            "retry_round": diag["retry_round"],
        },
        "progress_4p": {
            "paipu_total": cur_paipu,
            "scored_done": cur_done,
            "remaining_unscored": missing_now,
            "newly_crawled": max(0, cur_paipu - int(meta.get("baseline_paipu_4p") or 0)),
            "newly_scored": max(0, cur_done - int(meta.get("baseline_scored_4p") or 0)),
        },
        "issues": diag["issues"],
        "audit": audit_summary,
        "log_tail": lines[-n_tail:],
    }


# ── MCP Server 注册 ─────────────────────────────────────────────

def create_server() -> Any:
    """构建并注册全部 9 个雀魂分析与同步工具。"""
    try:
        from mcp.server.mcpserver import MCPServer as _ServerCls
    except ImportError:
        from mcp.server.fastmcp import FastMCP as _ServerCls  # type: ignore[no-redef]

    mcp = _ServerCls(
        name="majoul-analysis",
        instructions=(
            "雀魂对局专属分析与增量同步服务（仅操作本地配置的默认主号）。"
            "所有分析工具均支持时间范围、房间、顺位筛选；同步工具采用「预估→异步启动→查进度」模式。"
        ),
    )

    @mcp.tool(
        description="查看当前主号四麻/三麻局数、Mortal 评分覆盖率、最后更新时间、数据对齐审计结果及是否有同步任务在运行。"
    )
    def get_status() -> str:
        return json.dumps(impl_get_status(resolve_primary_context()), ensure_ascii=False, indent=2)

    @mcp.tool(
        description=(
            "获取当前主号战绩总览：均顺、顺位分布、Rating 中位数、牌效率四维（基础/立直/和铳/副露后）及全量段位/安定段位。"
            "支持按时间范围（date_from/date_to，YYYY-MM-DD）、房间（如 ['王座间','玉之间'] 或 ['south']/['east']）、"
            "顺位（如 [4] 或 [1,2]）与近 N 局（last_n_games）筛选。"
        )
    )
    def get_overview(
        variant: str = "4p",
        date_from: str | None = None,
        date_to: str | None = None,
        rooms: list[str] | None = None,
        ranks: list[int] | None = None,
        last_n_games: int | None = None,
    ) -> str:
        res = impl_get_overview(
            resolve_primary_context(),
            variant=variant,
            date_from=date_from,
            date_to=date_to,
            rooms=rooms,
            ranks=ranks,
            last_n_games=last_n_games,
        )
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool(
        description=(
            "按时间范围、房间、顺位、Rating 区间筛选当前主号的对局列表，支持按时间/Rating/点数排序。"
            "sort_by 可选：time_desc / time_asc / rating_asc / rating_desc / score_asc / score_desc。"
        )
    )
    def query_games(
        variant: str = "4p",
        date_from: str | None = None,
        date_to: str | None = None,
        rooms: list[str] | None = None,
        ranks: list[int] | None = None,
        min_rating: float | None = None,
        max_rating: float | None = None,
        sort_by: str = "time_desc",
        limit: int = 20,
    ) -> str:
        res = impl_query_games(
            resolve_primary_context(),
            variant=variant,
            date_from=date_from,
            date_to=date_to,
            rooms=rooms,
            ranks=ranks,
            min_rating=min_rating,
            max_rating=max_rating,
            sort_by=sort_by,
            limit=limit,
        )
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool(
        description=(
            "读取单局四麻的【全量】Mortal 逐手偏离复盘（不受网页 3 条截断限制），按 Q 值损失降序返回。"
            "uuid 支持传具体对局 uuid，或快捷值 'latest'（最近一局）/ 'worst_rating' / 'best_rating'；"
            "kinds 可筛选 ['heqie','furo','riichi','defense']。"
        )
    )
    def get_game_review(
        uuid: str = "latest",
        kinds: list[str] | None = None,
        min_q_loss: float | None = None,
        limit: int = 30,
    ) -> str:
        res = impl_get_game_review(
            resolve_primary_context(),
            uuid=uuid,
            kinds=kinds,
            min_q_loss=min_q_loss,
            limit=limit,
        )
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool(
        description=(
            "跨局全局恶手榜（基于全量 mortal_decisions.csv 按 Q 值损失排序）。"
            "支持按时间范围、房间、顺位、近 N 局、决策类型（heqie/furo/riichi/defense）及巡目区间筛选。"
        )
    )
    def get_top_blunders(
        date_from: str | None = None,
        date_to: str | None = None,
        rooms: list[str] | None = None,
        ranks: list[int] | None = None,
        last_n_games: int | None = None,
        kinds: list[str] | None = None,
        junme_min: int | None = None,
        junme_max: int | None = None,
        limit: int = 15,
    ) -> str:
        res = impl_get_top_blunders(
            resolve_primary_context(),
            date_from=date_from,
            date_to=date_to,
            rooms=rooms,
            ranks=ranks,
            last_n_games=last_n_games,
            kinds=kinds,
            junme_min=junme_min,
            junme_max=junme_max,
            limit=limit,
        )
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool(
        description=(
            "获取四维决策画像（何切/副露/立直/防守一致率与平均 Q 损，自动标出短板）、早中晚巡目偏离率、"
            "过程×结果背离统计与自查报告结论。支持时间范围、房间、顺位与近 N 局筛选。"
        )
    )
    def get_diagnosis(
        date_from: str | None = None,
        date_to: str | None = None,
        rooms: list[str] | None = None,
        ranks: list[int] | None = None,
        last_n_games: int | None = None,
    ) -> str:
        res = impl_get_diagnosis(
            resolve_primary_context(),
            date_from=date_from,
            date_to=date_to,
            rooms=rooms,
            ranks=ranks,
            last_n_games=last_n_games,
        )
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool(
        description=(
            "同步前免费预估（不花钱、不启浏览器）：探测牌谱屋四麻/三麻新增房间、统计本地未评分缺口、"
            "查询 YesCaptcha 当前余额并估算费用。"
        )
    )
    def preview_sync(include_3p: bool = True) -> str:
        res = impl_preview_sync(resolve_primary_context(), include_3p=include_3p)
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool(
        description=(
            "后台异步启动当前主号的数据更新任务，立即返回 job_id（含单任务互斥锁防重复扣费）。"
            "mode 可选：'full'（增量抓取+评分+回填+报表+对账）、'crawl_only'（只抓牌谱不花钱）、"
            "'score_only'（只补跑未评分局）、'rebuild_only'（0 费用重算统计与报表）。"
            "workers=0（默认）按待评局数自动动态分档（1局→1, 2-8局→2, 9+局→3，默认自动上限3）；传正整数可手动指定（上限4）。"
        )
    )
    def start_sync(
        mode: str = "full",
        include_3p: bool = True,
        workers: int = 0,
        rounds: int = 3,
        limit: int = 0,
    ) -> str:
        res = impl_start_sync(
            resolve_primary_context(),
            mode=mode,
            include_3p=include_3p,
            workers=workers,
            rounds=rounds,
            limit=limit,
        )
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool(
        description=(
            "查询同步任务实时进度（当前阶段、已完成/总待跑局数、重试轮次、是否疑似卡死、脱敏日志尾行、"
            "故障归类与收尾对账结果）。job_id 省略时查最近一次；传 cancel=true 可安全中止运行中的任务。"
        )
    )
    def get_sync_status(
        job_id: str | None = None,
        cancel: bool = False,
        tail_lines: int = 25,
    ) -> str:
        res = impl_get_sync_status(
            resolve_primary_context(),
            job_id=job_id,
            cancel=cancel,
            tail_lines=tail_lines,
        )
        return json.dumps(res, ensure_ascii=False, indent=2)

    return mcp


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m majoul mcp", description="启动雀魂分析台本地 MCP 服务")
    ap.add_argument("--run-job", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--job-id", default="", help=argparse.SUPPRESS)
    ap.add_argument("--mode", default="full", help=argparse.SUPPRESS)
    ap.add_argument("--with-3p", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--workers", type=int, default=batch.AUTO_WORKERS, help=argparse.SUPPRESS)
    ap.add_argument("--rounds", type=int, default=3, help=argparse.SUPPRESS)
    ap.add_argument("--limit", type=int, default=0, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    if args.run_job:
        return _run_job_entrypoint(args)

    server = create_server()
    server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
