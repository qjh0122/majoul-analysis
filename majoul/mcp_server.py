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
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from . import (
    __version__,
    audit,
    batch,
    crawl,
    dataset,
    datasets,
    rankpts,
    report,
    selfcheck,
    sync,
    three,
)
from .captcha import CaptchaError, YesCaptcha
from .config import (
    DATA_ROOT,
    ENV_FILE,
    REPORT_FILE,
    ROOT,
    WEB_DIR,
    Settings,
    read_dotenv,
)

MCP_SCHEMA_VERSION = "2.0"
JOBS_DIR = ROOT / "build" / "mcp_jobs"
LOCK_FILE = JOBS_DIR / "active.lock"
STALL_THRESHOLD_SEC = 180
EST_COST_POINTS_PER_GAME = 30.0  # YesCaptcha 1000 点 = ¥1，30 点 ≈ ¥0.03/局

ROOM_ALIAS_MAP: dict[str, set[str]] = {
    "throne": {"Throne"},
    "王座": {"Throne"},
    "王座间": {"Throne"},
    "王座南": {"Throne"},
    "三王座南": {"Throne"},
    "throne east": {"Throne East"},
    "王座东": {"Throne East"},
    "三王座东": {"Throne East"},
    "王座间（东）": {"Throne East"},
    "王座间(东)": {"Throne East"},
    "jade": {"Jade"},
    "玉": {"Jade"},
    "玉之间": {"Jade"},
    "玉南": {"Jade"},
    "三玉南": {"Jade"},
    "jade east": {"Jade East"},
    "玉东": {"Jade East"},
    "三玉东": {"Jade East"},
    "玉之间（东）": {"Jade East"},
    "玉之间(东)": {"Jade East"},
    "gold": {"Gold"},
    "金": {"Gold"},
    "金之间": {"Gold"},
    "金南": {"Gold"},
    "三金南": {"Gold"},
    "gold east": {"Gold East"},
    "金东": {"Gold East"},
    "三金东": {"Gold East"},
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
_WORKERS_RE = re.compile(r"(?:并发|动态并发|并行)\s*[=：:→]?\s*(\d+)\s*(?:个)?(?:进程|线程|worker)?|workers\s*=\s*(\d+)", re.I)

_DAN_ORDER_MAP = {"Nv": 1, "Ad": 2, "Ex": 3, "Ms": 4, "St": 5, "Cl": 6}
_DAN_LABEL_MAP = {"Nv": "初", "Ad": "士", "Ex": "杰", "Ms": "豪", "St": "圣", "Cl": "魂"}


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


def _extract_room_labels(raw: dict[str, Any], variant: str = "4p") -> dict[str, str]:
    """统一抽取房间英文键 -> 中文名映射（兼容四麻 str 映射与三麻嵌套 dict 聚合）。"""
    v = (variant or "4p").strip().lower()
    base: dict[str, str] = dict(three.ROOM_CN if v == "3p" else dataset.ROOM_LABEL)
    raw_rooms = raw.get("rooms")
    if isinstance(raw_rooms, dict):
        for key, val in raw_rooms.items():
            if isinstance(val, str) and val.strip():
                base[key] = val.strip()
            elif isinstance(val, dict):
                lbl = val.get("roomLabel")
                if isinstance(lbl, str) and lbl.strip():
                    base[key] = lbl.strip()
    return base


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
                    "dora": (row.get("dora") or "").strip(),
                    "jikaze": (row.get("jikaze") or "").strip(),
                    "kyokuRank": dataset.to_int(row.get("kyoku_rank")),
                    "kyokuScore": dataset.to_int(row.get("kyoku_score")),
                    "oppRiichi": dataset.to_int(row.get("opp_riichi")) or 0,
                    "fuuros": (row.get("fuuros") or "").strip(),
                    "tilesLeft": dataset.to_int(row.get("tiles_left")),
                    "furiten": bool(dataset.to_int(row.get("furiten"))),
                    "candidates": (row.get("candidates") or "").strip(),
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


def _parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).strip().replace("Z", "")
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:19], fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _format_time_ago(value: str | None, *, now: datetime | None = None) -> str | None:
    dt = _parse_iso_dt(value)
    if dt is None:
        return None
    ref = now or datetime.now()
    delta_sec = int((ref - dt).total_seconds())
    if delta_sec < -300:
        return None
    if delta_sec < 60:
        return "刚刚"
    if delta_sec < 3600:
        return f"{delta_sec // 60}分前"
    if delta_sec < 86400:
        return f"{delta_sec // 3600}小时前"
    days = delta_sec // 86400
    if days < 60:
        return f"{days}天前"
    return f"{days // 30}个月前"


def _format_short_ts(value: str | None) -> str:
    """统一将 ISO / 空格时间戳格式化为 YYYY-MM-DD HH:MM（截到分钟，去 T）。"""
    if not value:
        return "-"
    return str(value).strip().replace("T", " ")[:16]


def _fmt_num(val: Any, spec: str, suffix: str = "") -> str:
    """按固定小数位格式化数值，缺值返回 '-'。"""
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return f"{val:{spec}}{suffix}"
    return "-"


def _format_kyoku(kyoku: Any, honba: Any = 0) -> str:
    """将 0-based kyoku 编号转为可读局名（0-3 东1-4局，4-7 南1-4局，8-11 西1-4局，12-15 北1-4局）。"""
    if kyoku is None or kyoku == "":
        return ""
    text = str(kyoku).strip()
    label = text
    try:
        v = int(text)
    except ValueError:
        v = -1
    if v >= 0:
        winds = ("东", "南", "西", "北")
        wind = winds[v // 4] if (v // 4) < len(winds) else f"第{v // 4 + 1}场"
        label = f"{wind}{(v % 4) + 1}局"
    try:
        h = int(honba or 0)
    except (TypeError, ValueError):
        h = 0
    if h > 0 and "本场" not in label:
        label = f"{label}{h}本场"
    return label


def _build_meta(
    *,
    matched_games: int | None = None,
    analyzed_games: int | None = None,
    imported_at: str | None = None,
    last_game: str | None = None,
    notes: list[str] | None = None,
) -> dict[str, Any]:
    warning: str | None = None
    if matched_games is not None:
        if matched_games == 0:
            warning = "当前筛选条件下无匹配对局。"
        elif matched_games < 30:
            warning = f"当前样本量偏小（{matched_games} 局 < 30 局），顺位率、安定段位与牌风标签波动较大，仅供参考。"
    elif analyzed_games is not None and 0 < analyzed_games < 20:
        warning = f"当前已评分样本偏小（{analyzed_games} 局 < 20 局），统计波动较大。"

    return {
        "schema_version": MCP_SCHEMA_VERSION,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "data_freshness": {
            "imported_at": imported_at,
            "last_game": last_game,
            "last_game_ago": _format_time_ago(last_game),
        },
        "sample_warning": warning,
        "notes": notes or [],
    }


def _dan_order(dan: str | None) -> tuple[int, int]:
    if not dan:
        return (0, 0)
    m = re.match(r"^([A-Za-z]+)(\d+)$", str(dan).strip())
    if not m:
        return (0, 0)
    major = _DAN_ORDER_MAP.get(m.group(1), 0)
    return (major, int(m.group(2)))


def _dan_label(dan: str | None) -> str | None:
    if not dan:
        return None
    m = re.match(r"^([A-Za-z]+)(\d+)$", str(dan).strip())
    if not m:
        return str(dan)
    prefix = _DAN_LABEL_MAP.get(m.group(1))
    return f"{prefix}{m.group(2)}" if prefix else str(dan)


def _extract_rank_progress(
    all_games: list[dict[str, Any]],
    rp: dict[str, Any],
    *,
    stable: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """提取当前段位分、历史最高段位分以及预计升段所需局数。"""
    latest_dan = rp.get("latestDan")
    latest_dan_label = rp.get("latestDanLabel") or _dan_label(latest_dan)

    current_score: float | None = None
    max_score: float | None = None
    # all_games 默认按时间倒序，取最新一条含 danScore 的记录
    for g in all_games:
        if g.get("danScore") is not None:
            current_score = round(float(g["danScore"]), 1)
            if g.get("danMax") is not None:
                max_score = round(float(g["danMax"]), 1)
            if not latest_dan and g.get("dan"):
                latest_dan = g.get("dan")
                latest_dan_label = _dan_label(latest_dan)
            break

    peak_dan: str | None = None
    peak_score: float | None = None
    peak_max: float | None = None
    best_key: tuple[int, int, float] = (-1, -1, -1e9)
    for g in all_games:
        d = g.get("dan")
        sc = g.get("danScore")
        if not d or sc is None:
            continue
        order = _dan_order(d)
        key = (order[0], order[1], float(sc))
        if key > best_key:
            best_key = key
            peak_dan = d
            peak_score = round(float(sc), 1)
            peak_max = round(float(g["danMax"]), 1) if g.get("danMax") is not None else None

    expected_pt: float | None = None
    ladder = (
        (stable.get("ladder") if isinstance(stable, dict) else None)
        or (rp.get("stableSearch") or {}).get("ladder")
        or []
    )
    if latest_dan_label and ladder:
        for entry in ladder:
            if entry.get("label") == latest_dan_label and entry.get("expected") is not None:
                expected_pt = round(float(entry["expected"]), 2)
                break

    est_games_to_promote: int | None = None
    if current_score is not None and max_score is not None and expected_pt is not None and expected_pt > 0:
        remain = max_score - current_score
        est_games_to_promote = 0 if remain <= 0 else int(round(remain / expected_pt))

    def _fmt_pt(val: float | None) -> str:
        if val is None:
            return "?"
        return str(int(round(val))) if abs(val - round(val)) < 1e-6 else f"{val:.1f}"

    current_text = None
    if latest_dan_label:
        if current_score is not None and max_score is not None:
            current_text = f"{latest_dan_label} {_fmt_pt(current_score)}/{_fmt_pt(max_score)}"
        else:
            current_text = latest_dan_label

    peak_dan_label = _dan_label(peak_dan)
    peak_text = None
    if peak_dan_label:
        if peak_score is not None and peak_max is not None:
            peak_text = f"{peak_dan_label} {_fmt_pt(peak_score)}/{_fmt_pt(peak_max)}"
        else:
            peak_text = peak_dan_label

    return {
        "current_score": current_score,
        "max_score": max_score,
        "current_text": current_text,
        "peak_dan": peak_dan,
        "peak_dan_label": peak_dan_label,
        "peak_score": peak_score,
        "peak_max": peak_max,
        "peak_text": peak_text,
        "expected_pt_per_game": expected_pt,
        "est_games_to_promote": est_games_to_promote,
    }


def _resolve_3p_stable(
    raw: dict[str, Any],
    rp: dict[str, Any],
    all_games: list[dict[str, Any]],
    applied_rooms: list[str] | None = None,
) -> dict[str, Any] | None:
    """从三麻 ``raw['rooms']`` 选取最合适的房间安定段（优先显式单房，再按当前段位主场房间）。"""
    raw_rooms = raw.get("rooms")
    if not isinstance(raw_rooms, dict) or not raw_rooms:
        return rp.get("stable")

    def _get_stable(room_key: str | None) -> dict[str, Any] | None:
        if not room_key:
            return None
        entry = raw_rooms.get(room_key)
        if isinstance(entry, dict) and isinstance(entry.get("stable"), dict):
            return entry["stable"]
        return None

    # 1. 用户显式指定单个房间时，直接返回该房间的安定段（即便样本不足）
    if applied_rooms and len(applied_rooms) == 1:
        st = _get_stable(applied_rooms[0])
        if st is not None:
            return st

    # 2. 按当前段位对应主场房间 -> 最近对局房间 -> mainRoom/defaultRoom -> 局数最多房间
    candidates: list[str] = []
    latest_dan = rp.get("latestDan") or (all_games[0].get("dan") if all_games else None)
    if latest_dan:
        m = re.match(r"^([A-Za-z]+)", str(latest_dan).strip())
        if m:
            major = m.group(1)
            level_room_map = (rp.get("constants") or {}).get("levelRoom") or rankpts.LEVEL_ROOM
            if isinstance(level_room_map, dict) and level_room_map.get(major):
                candidates.append(str(level_room_map[major]))

    if all_games and all_games[0].get("room"):
        candidates.append(str(all_games[0]["room"]))
    for key in (rp.get("mainRoom"), raw.get("defaultRoom")):
        if key:
            candidates.append(str(key))

    by_count = sorted(
        (k for k, v in raw_rooms.items() if isinstance(v, dict)),
        key=lambda k: int((raw_rooms[k] or {}).get("count") or 0),
        reverse=True,
    )
    candidates.extend(by_count)

    seen: set[str] = set()
    ordered: list[str] = []
    for c in candidates:
        if c not in seen:
            seen.add(c)
            ordered.append(c)

    # 优先选样本充足且带 label 的安定段
    for c in ordered:
        st = _get_stable(c)
        if st and st.get("label") and not st.get("insufficient"):
            return st
    for c in ordered:
        st = _get_stable(c)
        if st is not None:
            return st
    return rp.get("stable")


def _extract_3p_efficiency(
    raw: dict[str, Any],
    applied_rooms: list[str] | None = None,
) -> dict[str, Any] | None:
    """从三麻 ``raw['rooms'][r]['extended']`` 汇总牌效率指标（与四麻同构，附 room_aggregate 口径标记）。"""
    raw_rooms = raw.get("rooms")
    if not isinstance(raw_rooms, dict) or not raw_rooms:
        return None

    selected: list[tuple[str, dict[str, Any]]] = []
    for k, v in raw_rooms.items():
        if not isinstance(v, dict) or not isinstance(v.get("extended"), dict):
            continue
        if applied_rooms and k not in applied_rooms:
            continue
        selected.append((k, v))

    if not selected:
        return None

    def _weighted(ext_key: str) -> float | None:
        num = 0.0
        den = 0.0
        raw_vals: list[float] = []
        for _, entry in selected:
            val = (entry.get("extended") or {}).get(ext_key)
            if val is None:
                continue
            try:
                fval = float(val)
            except (TypeError, ValueError):
                continue
            raw_vals.append(fval)
            w = float(entry.get("count") or 0)
            if w > 0:
                num += fval * w
                den += w
        if den > 0:
            return num / den
        return (sum(raw_vals) / len(raw_vals)) if raw_vals else None

    def _sum_int(ext_key: str) -> int | None:
        vals = []
        for _, entry in selected:
            val = (entry.get("extended") or {}).get(ext_key)
            if val is not None:
                try:
                    vals.append(int(val))
                except (TypeError, ValueError):
                    pass
        return sum(vals) if vals else None

    def _max_int(ext_key: str) -> int | None:
        vals = []
        for _, entry in selected:
            val = (entry.get("extended") or {}).get(ext_key)
            if val is not None:
                try:
                    vals.append(int(val))
                except (TypeError, ValueError):
                    pass
        return max(vals) if vals else None

    def _pct100(val: float | None) -> float | None:
        return round(val * 100.0, 2) if val is not None else None

    agari_pct = _pct100(_weighted("和牌率"))
    houjuu_pct = _pct100(_weighted("放铳率"))
    diff_pct = (
        round(agari_pct - houjuu_pct, 2)
        if agari_pct is not None and houjuu_pct is not None
        else None
    )

    source_rooms = [k for k, _ in selected]
    source_games = sum(int(entry.get("count") or 0) for _, entry in selected)

    return {
        "scope": "room_aggregate",
        "source_rooms": source_rooms,
        "source_games": source_games,
        "agari_rate_pct": agari_pct,
        "houjuu_rate_pct": houjuu_pct,
        "agari_houjuu_diff_pct": diff_pct,
        "tsumo_rate_of_agari_pct": _pct100(_weighted("自摸率")),
        "ryukyoku_rate_pct": _pct100(_weighted("流局率")),
        "reach_rate_pct": _pct100(_weighted("立直率")),
        "furo_rate_pct": _pct100(_weighted("副露率")),
        "avg_win_pts": _round_opt(_weighted("平均打点"), 0),
        "avg_deal_pts": _round_opt(_weighted("平均铳点"), 0),
        "net_pts_per_kyoku": _round_opt(_weighted("净打点效率"), 1),
        "reach_agari_rate_pct": _pct100(_weighted("立直后和牌率")),
        "reach_houjuu_rate_pct": _pct100(_weighted("立直后放铳率")),
        "furo_agari_rate_pct": _pct100(_weighted("副露后和牌率")),
        "furo_houjuu_rate_pct": _pct100(_weighted("副露后放铳率")),
        "dama_rate_pct": _pct100(_weighted("默听率")),
        "ippatsu_rate_pct": _pct100(_weighted("一发率")),
        "uradora_rate_pct": _pct100(_weighted("里宝率")),
        "blown_rate_pct": _pct100(_weighted("被炸率")),
        "yakuman": _sum_int("役满"),
        "counted_yakuman": _sum_int("累计役满"),
        "max_han": _max_int("最大累计番数"),
    }


def _compute_recent_form(
    games: list[dict[str, Any]], *, now: datetime | None = None
) -> dict[str, Any]:
    """计算近 10 战顺位序列、近 1 日/7 日/30 日活跃局数与最近对战时间。"""
    ordered = sorted(games, key=lambda g: g.get("startTime") or "", reverse=True)
    recent_ranks = [int(g["rank"]) for g in ordered[:10] if g.get("rank") is not None]
    last_game = ordered[0].get("startTime") if ordered else None
    ref = now or datetime.now()
    c1 = c7 = c30 = 0
    for g in ordered:
        dt = _parse_iso_dt(g.get("startTime"))
        if dt is None:
            continue
        delta = ref - dt
        if delta <= timedelta(days=1):
            c1 += 1
        if delta <= timedelta(days=7):
            c7 += 1
        if delta <= timedelta(days=30):
            c30 += 1

    return {
        "recent_ranks": recent_ranks,
        "recent_ranks_str": "[" + "".join(str(r) for r in recent_ranks) + "]" if recent_ranks else "[]",
        "activity": {"last_1d": c1, "last_7d": c7, "last_30d": c30},
        "last_game": last_game,
        "last_game_ago": _format_time_ago(last_game, now=ref),
    }


def _load_baseline_data(raw: dict[str, Any], ctx: PrimaryContext) -> dict[str, Any] | None:
    base = raw.get("baseline")
    if isinstance(base, dict) and base.get("rooms"):
        return base
    path = ctx.web_dir / "data" / "baseline.json"
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
    return None


def _compute_vs_baseline(
    *,
    filtered: list[dict[str, Any]],
    applied: dict[str, Any],
    avg_rank: float | None,
    rank_dist: dict[str, Any],
    efficiency: dict[str, Any] | None,
    rp: dict[str, Any],
    raw: dict[str, Any],
    ctx: PrimaryContext,
) -> dict[str, Any] | None:
    """将当前样本与牌谱屋同房同段位均值做差值对照（仅四麻南场有基准）。"""
    base = _load_baseline_data(raw, ctx)
    if not base or not efficiency:
        return None
    rooms_table = base.get("rooms") or {}
    applied_rooms = applied.get("rooms") or []
    target_room: str | None = None
    if len(applied_rooms) == 1 and applied_rooms[0] in rooms_table:
        target_room = applied_rooms[0]
    else:
        # 若筛选结果全在同一基准房间，或使用主号主战场
        unique_rooms = {g.get("room") for g in filtered if g.get("room")}
        if len(unique_rooms) == 1:
            only_room = next(iter(unique_rooms))
            if only_room in rooms_table:
                target_room = only_room
        elif not applied_rooms and rp.get("mainRoom") in rooms_table:
            target_room = rp.get("mainRoom")

    if not target_room:
        return None

    room_dan_map = rooms_table.get(target_room) or {}
    target_dan = rp.get("latestDan")
    if target_dan not in room_dan_map:
        return None

    bm = room_dan_map[target_dan]
    bm_avg_rank = bm.get("avgRank")
    bm_win = round(bm["winRate"] * 100.0, 2) if bm.get("winRate") is not None else None
    bm_deal = round(bm["dealInRate"] * 100.0, 2) if bm.get("dealInRate") is not None else None
    bm_call = round(bm["callRate"] * 100.0, 2) if bm.get("callRate") is not None else None
    bm_riichi = round(bm["riichiRate"] * 100.0, 2) if bm.get("riichiRate") is not None else None
    bm_fourth = round(bm["fourthRate"] * 100.0, 2) if bm.get("fourthRate") is not None else None

    def _diff(a: float | None, b: float | None, digits: int = 2) -> float | None:
        if a is None or b is None:
            return None
        return round(a - b, digits)

    my_fourth = (rank_dist.get("4") or {}).get("rate_pct")
    return {
        "room": target_room,
        "room_label": _extract_room_labels(raw, "4p").get(target_room, target_room),
        "dan": target_dan,
        "dan_label": _dan_label(target_dan),
        "benchmark": {
            "avg_rank": bm_avg_rank,
            "fourth_rate_pct": bm_fourth,
            "agari_rate_pct": bm_win,
            "houjuu_rate_pct": bm_deal,
            "furo_rate_pct": bm_call,
            "reach_rate_pct": bm_riichi,
        },
        "delta": {
            "avg_rank": _diff(avg_rank, bm_avg_rank, 3),
            "fourth_rate_pct": _diff(my_fourth, bm_fourth, 2),
            "agari_rate_pct": _diff(efficiency.get("agari_rate_pct"), bm_win, 2),
            "houjuu_rate_pct": _diff(efficiency.get("houjuu_rate_pct"), bm_deal, 2),
            "furo_rate_pct": _diff(efficiency.get("furo_rate_pct"), bm_call, 2),
            "reach_rate_pct": _diff(efficiency.get("reach_rate_pct"), bm_riichi, 2),
        },
    }


def _compute_style_tags(
    efficiency: dict[str, Any] | None,
    filtered: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """基于透明量化阈值生成牌风标签（每条均附指标、数值与判定依据）。"""
    if not efficiency or not filtered:
        return []
    tags: list[dict[str, Any]] = []
    agari = efficiency.get("agari_rate_pct")
    houjuu = efficiency.get("houjuu_rate_pct")
    furo = efficiency.get("furo_rate_pct")
    reach = efficiency.get("reach_rate_pct")
    avg_win = efficiency.get("avg_win_pts")
    avg_deal = efficiency.get("avg_deal_pts")
    kyoku = efficiency.get("kyoku") or 0

    if houjuu is not None:
        if houjuu <= 11.8:
            tags.append({"tag": "#防守稳健型", "metric": "houjuu_rate_pct", "value": houjuu, "basis": "放铳率 ≤ 11.8%"})
        elif houjuu >= 14.5:
            tags.append({"tag": "#高风险强攻型", "metric": "houjuu_rate_pct", "value": houjuu, "basis": "放铳率 ≥ 14.5%"})

    if agari is not None and houjuu is not None:
        diff = round(agari - houjuu, 2)
        if diff >= 10.5:
            tags.append({"tag": "#和铳差优势", "metric": "agari_houjuu_diff_pct", "value": diff, "basis": "和铳差 ≥ +10.5%"})
        elif diff <= 6.5:
            tags.append({"tag": "#和铳差偏紧", "metric": "agari_houjuu_diff_pct", "value": diff, "basis": "和铳差 ≤ +6.5%"})

    if furo is not None:
        if furo >= 36.0:
            tags.append({"tag": "#高频副露型", "metric": "furo_rate_pct", "value": furo, "basis": "副露率 ≥ 36%"})
        elif furo <= 26.0 and reach is not None and reach >= 19.5:
            tags.append({"tag": "#门清立直型", "metric": "furo_rate_pct", "value": furo, "basis": "副露率 ≤ 26% 且立直率 ≥ 19.5%"})
        elif 30.0 <= furo < 36.0:
            tags.append({"tag": "#中度副露型", "metric": "furo_rate_pct", "value": furo, "basis": "副露率 30%–36%"})

    if avg_win is not None:
        if avg_win >= 6800:
            tags.append({"tag": "#高打点重炮型", "metric": "avg_win_pts", "value": int(avg_win), "basis": "平均和了打点 ≥ 6800"})
        elif avg_win <= 5800:
            tags.append({"tag": "#速攻小和型", "metric": "avg_win_pts", "value": int(avg_win), "basis": "平均和了打点 ≤ 5800"})

    if avg_deal is not None and avg_deal >= 5500:
        tags.append({"tag": "#放铳偏贵", "metric": "avg_deal_pts", "value": int(avg_deal), "basis": "平均放铳点数 ≥ 5500"})

    if kyoku >= 50:
        bombed = int(_sum_field(filtered, "bombed"))
        bombed_rate = round(100.0 * bombed / kyoku, 2)
        if bombed_rate >= 1.5:
            tags.append({"tag": "#被炸体质", "metric": "bombed_rate_pct", "value": bombed_rate, "basis": f"被炸 {bombed} 次（占 {bombed_rate}% ≥ 1.5%）"})

    return tags


def _normalize_game_skills(skills_raw: dict[str, Any] | None) -> dict[str, dict[str, Any]] | None:
    if not isinstance(skills_raw, dict):
        return None
    out: dict[str, dict[str, Any]] = {}
    for k in ("heqie", "furo", "riichi", "defense"):
        vals = skills_raw.get(k)
        if isinstance(vals, list) and len(vals) >= 3:
            decs = int(vals[0] or 0)
            matches = int(vals[1] or 0)
            qloss = float(vals[2] or 0.0)
            item: dict[str, Any] = {
                "label": SKILL_LABELS[k],
                "decisions": decs,
                "matches": matches,
                "match_rate_pct": _pct(matches, decs),
                "avg_q_loss": round(qloss / decs, 4) if decs > 0 else None,
                "total_q_loss": round(qloss, 3),
            }
            if len(vals) >= 4 and vals[3] is not None:
                bl = int(vals[3] or 0)
                item["blunders"] = bl
                item["blunder_rate_pct"] = _pct(bl, decs)
            if len(vals) >= 6 and k in ("furo", "riichi"):
                item["over_act"] = int(vals[4] or 0)
                item["under_act"] = int(vals[5] or 0)
            out[k] = item
        elif isinstance(vals, dict):
            out[k] = vals
    return out or None


def _scope_label(applied: dict[str, Any], room_labels: dict[str, str], variant: str = "4p") -> str:
    parts: list[str] = ["三麻" if variant == "3p" else "四麻"]
    rooms = applied.get("rooms")
    if rooms:
        parts.append("/".join(room_labels.get(r, r) for r in rooms))
    else:
        parts.append("全房间")
    if applied.get("date_from") or applied.get("date_to"):
        parts.append(f"{applied.get('date_from') or '..'}~{applied.get('date_to') or '..'}")
    if applied.get("ranks"):
        parts.append(f"顺位{applied['ranks']}")
    if applied.get("last_n_games"):
        parts.append(f"近{applied['last_n_games']}战")
    return " · ".join(parts)


# ── 核心业务实现（供 MCP 工具与单元测试直接调用）────────────────────

def impl_get_status(ctx: PrimaryContext) -> dict[str, Any]:
    active_job = _active_job_summary()
    yescaptcha_configured = bool(_captcha_key(ctx.env_file))

    report_info: dict[str, Any] = {"exists": REPORT_FILE.exists(), "path": REPORT_FILE.name}
    if REPORT_FILE.exists():
        st_rep = REPORT_FILE.stat()
        mtime_iso = datetime.fromtimestamp(st_rep.st_mtime).isoformat(timespec="seconds")
        report_info.update(
            {
                "size_kb": round(st_rep.st_size / 1024.0, 1),
                "updated_at": mtime_iso,
                "updated_ago": _format_time_ago(mtime_iso),
            }
        )

    info: dict[str, Any] = {
        "player": {"name": ctx.player_name, "sapkId": ctx.player_id},
        "datasets": {},
        "report_html": report_info,
        "yescaptcha_configured": yescaptcha_configured,
        "audit": None,
        "active_sync_job": active_job,
    }

    last_game_4p: str | None = None
    imported_4p: str | None = None
    for variant, path in (("4p", ctx.dataset_4p), ("3p", ctx.dataset_3p)):
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            st = raw.get("stats") or {}
            games = raw.get("games") or []
            total = st.get("total", len(games))
            analyzed = st.get("analyzed", 0)
            last_game = st.get("lastGame") or (games[0].get("startTime") if games else None)
            rp = raw.get("rankPoints") or {}
            progress = _extract_rank_progress(games, rp)
            if variant == "4p":
                last_game_4p = last_game
                imported_4p = raw.get("importedAt")
            info["datasets"][variant] = {
                "exists": True,
                "games": total,
                "analyzed": analyzed,
                "unscored": max(0, total - analyzed) if variant == "4p" else 0,
                "first_game": st.get("firstGame"),
                "last_game": last_game,
                "last_game_ago": _format_time_ago(last_game),
                "imported_at": raw.get("importedAt"),
                "latest_dan": rp.get("latestDanLabel"),
                "dan_progress": {
                    "current": progress["current_text"],
                    "peak": progress["peak_text"],
                },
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

    info["meta"] = _build_meta(imported_at=imported_4p, last_game=last_game_4p)

    # 紧凑状态卡片
    lines = [f"【主号状态】{ctx.player_name}（ID: {ctx.player_id}）"]
    d4 = info["datasets"].get("4p") or {}
    if d4.get("exists"):
        dan4 = (d4.get("dan_progress") or {}).get("current") or d4.get("latest_dan") or "-"
        ago4 = f"（{d4['last_game_ago']}）" if d4.get("last_game_ago") else ""
        lines.append(
            f"四麻：{d4['games']} 局（已评 {d4['analyzed']} / 未评 {d4['unscored']}）| 段位 {dan4} | 最近对局 {_format_short_ts(d4.get('last_game'))}{ago4}"
        )
    else:
        lines.append("四麻：未生成数据集")
    d3 = info["datasets"].get("3p") or {}
    if d3.get("exists"):
        dan3 = (d3.get("dan_progress") or {}).get("current") or d3.get("latest_dan") or "-"
        ago3 = f"（{d3['last_game_ago']}）" if d3.get("last_game_ago") else ""
        lines.append(f"三麻：{d3['games']} 局 | 段位 {dan3} | 最近对局 {_format_short_ts(d3.get('last_game'))}{ago3}")
    audit_str = "通过" if (info["audit"] and info["audit"]["ok"]) else ("未检查" if not info["audit"] else f"异常({len(info['audit']['errors'])}错)")
    rep_str = f"已生成 {_fmt_num(report_info.get('size_kb'), '.1f', 'KB')}（{report_info.get('updated_ago') or _format_short_ts(report_info.get('updated_at'))}）" if report_info.get("exists") else "未生成"
    job_str = f"运行中({active_job['job_id']})" if active_job else "空闲"
    lines.append(f"报表：{rep_str} | 对账：{audit_str} | 同步任务：{job_str} | YesCaptcha：{'已配置' if yescaptcha_configured else '未配置'}")
    info["formatted_summary"] = "\n".join(lines)
    return {"formatted_summary": info["formatted_summary"], **{k: v for k, v in info.items() if k != "formatted_summary"}}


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
    else:
        efficiency = _extract_3p_efficiency(raw, applied_rooms=applied.get("rooms"))

    rp = raw.get("rankPoints") or {}
    resolved_stable = (
        _resolve_3p_stable(raw, rp, all_games, applied_rooms=applied.get("rooms"))
        if variant == "3p"
        else rp.get("stable")
    )
    progress = _extract_rank_progress(all_games, rp, stable=resolved_stable)
    recent_form = _compute_recent_form(filtered)
    room_labels = _extract_room_labels(raw, variant)

    rank_points_full = {
        "scope": "full_dataset",
        "latest_dan": rp.get("latestDan"),
        "latest_dan_label": rp.get("latestDanLabel"),
        "current_score": progress["current_score"],
        "max_score": progress["max_score"],
        "current_text": progress["current_text"],
        "peak_dan": progress["peak_dan"],
        "peak_dan_label": progress["peak_dan_label"],
        "peak_score": progress["peak_score"],
        "peak_max": progress["peak_max"],
        "peak_text": progress["peak_text"],
        "main_room": rp.get("mainRoom"),
        "stable": resolved_stable,
        "expected_pt_per_game": progress["expected_pt_per_game"],
        "est_games_to_promote": progress["est_games_to_promote"],
    }

    vs_baseline = (
        _compute_vs_baseline(
            filtered=filtered,
            applied=applied,
            avg_rank=summary["avg_rank"],
            rank_dist=rank_dist,
            efficiency=efficiency,
            rp=rp,
            raw=raw,
            ctx=ctx,
        )
        if variant == "4p"
        else None
    )
    style_tags = _compute_style_tags(efficiency, filtered) if variant == "4p" else []

    notes: list[str] = []
    if any(applied.get(k) is not None for k in ("date_from", "date_to", "rooms", "ranks", "last_n_games")):
        notes.append("rank_points 段位分与安定段位基于全量主战场数据集，其余指标均按当前筛选切片计算。")
    if variant == "3p" and efficiency:
        if any(applied.get(k) is not None for k in ("date_from", "date_to", "ranks", "last_n_games")):
            notes.append("三麻牌效率来自牌谱屋房间全量聚合，不随时间/顺位/近N局切片变化。")
        elif len(efficiency.get("source_rooms") or []) > 1:
            notes.append("三麻全房间牌效率按各房间局数加权汇总（牌谱屋聚合口径）。")
    meta = _build_meta(
        matched_games=n,
        analyzed_games=summary.get("analyzed"),
        imported_at=raw.get("importedAt"),
        last_game=recent_form.get("last_game"),
        notes=notes,
    )

    # 紧凑战绩卡片（兼顾 THsBot 式可读性与 Mortal 深度）
    scope_txt = _scope_label(applied, room_labels, variant=variant)
    dan_hdr = f"({progress['current_text']})" if progress["current_text"] else ""
    card_lines = [f"{ctx.player_name}{dan_hdr} - {scope_txt}（{n}战）"]
    if progress["peak_text"]:
        card_lines.append(f"最高段位: {progress['peak_text']}")
    act = recent_form["activity"]
    ago_txt = recent_form["last_game_ago"] or "-"
    card_lines.append(
        f"最近战绩: {recent_form['recent_ranks_str']} | 近1日/周/月: {act['last_1d']}/{act['last_7d']}/{act['last_30d']} | 最近对战: {ago_txt}"
    )
    if max_rank == 4:
        r_str = ", ".join(
            f"{rank_dist[str(i)]['rate_pct']:.1f}%" if rank_dist[str(i)]["rate_pct"] is not None else "-"
            for i in range(1, 5)
        )
        card_lines.append(f"1~4位: {r_str} (均顺 {_fmt_num(summary['avg_rank'], '.3f')})")
    else:
        r_str = ", ".join(
            f"{rank_dist[str(i)]['rate_pct']:.1f}%" if rank_dist[str(i)]["rate_pct"] is not None else "-"
            for i in range(1, 4)
        )
        card_lines.append(f"1~3位: {r_str} (均顺 {_fmt_num(summary['avg_rank'], '.3f')})")

    if efficiency:
        if variant == "3p":
            agg_tag = f"[全量聚合{efficiency.get('source_games', 0)}战] " if efficiency.get("scope") == "room_aggregate" else ""
            card_lines.append(
                f"{agg_tag}和/铳: {_fmt_num(efficiency['agari_rate_pct'], '.2f', '%')} / {_fmt_num(efficiency['houjuu_rate_pct'], '.2f', '%')} "
                f"(差 {_fmt_num(efficiency['agari_houjuu_diff_pct'], '+.2f', '%')}) | "
                f"副露/立直: {_fmt_num(efficiency['furo_rate_pct'], '.2f', '%')} / {_fmt_num(efficiency['reach_rate_pct'], '.2f', '%')}"
            )
            card_lines.append(
                f"平均打点/铳点: {int(efficiency['avg_win_pts']) if efficiency['avg_win_pts'] is not None else '-'} / "
                f"{int(efficiency['avg_deal_pts']) if efficiency['avg_deal_pts'] is not None else '-'} | "
                f"净打点效率: {_fmt_num(efficiency.get('net_pts_per_kyoku'), '+.0f', '/局')} | "
                f"自摸率: {_fmt_num(efficiency.get('tsumo_rate_of_agari_pct'), '.2f', '%')}"
            )
        else:
            card_lines.append(
                f"和/铳: {_fmt_num(efficiency['agari_rate_pct'], '.2f', '%')} / {_fmt_num(efficiency['houjuu_rate_pct'], '.2f', '%')} "
                f"(差 {_fmt_num(efficiency['agari_houjuu_diff_pct'], '+.2f', '%')}) | "
                f"副露/立直: {_fmt_num(efficiency['furo_rate_pct'], '.2f', '%')} / {_fmt_num(efficiency['reach_rate_pct'], '.2f', '%')}"
            )
            card_lines.append(
                f"平均打点/铳点: {int(efficiency['avg_win_pts']) if efficiency['avg_win_pts'] is not None else '-'} / "
                f"{int(efficiency['avg_deal_pts']) if efficiency['avg_deal_pts'] is not None else '-'} | "
                f"Mortal Rating 中位: {_fmt_num(summary.get('median_rating'), '.2f')} (一致率 {_fmt_num(summary.get('mean_match_rate_pct'), '.2f', '%')})"
            )
    stable = resolved_stable if isinstance(resolved_stable, dict) else {}
    if stable.get("label"):
        promo_txt = (
            f", 预计 {progress['est_games_to_promote']} 战后升段"
            if progress["est_games_to_promote"] is not None
            else ""
        )
        room_ctx = ""
        if variant == "3p" and stable.get("room"):
            s_room_lbl = room_labels.get(stable["room"], stable["room"])
            s_games = stable.get("games")
            room_ctx = f" ({s_room_lbl}{s_games}战)" if s_games else f" ({s_room_lbl})"
        card_lines.append(f"安定段: {stable['label']}{room_ctx}{promo_txt}")
    if vs_baseline:
        dlt = vs_baseline["delta"]
        card_lines.append(
            f"较同房同段基准({vs_baseline['room_label']}{vs_baseline['dan_label'] or ''}): "
            f"均顺 {dlt['avg_rank']:+.3f} | 和率 {dlt['agari_rate_pct']:+.2f}% | 铳率 {dlt['houjuu_rate_pct']:+.2f}%"
            if dlt["avg_rank"] is not None and dlt["agari_rate_pct"] is not None and dlt["houjuu_rate_pct"] is not None
            else f"基准对照: {vs_baseline['room_label']}{vs_baseline['dan_label'] or ''}"
        )
    if style_tags:
        card_lines.append("牌风: " + " ".join(t["tag"] for t in style_tags))
    if meta["sample_warning"]:
        card_lines.append(f"提示: {meta['sample_warning']}")

    return {
        "formatted_card": "\n".join(card_lines),
        "player": {"name": ctx.player_name, "sapkId": ctx.player_id},
        "variant": variant,
        "total_games_in_dataset": len(all_games),
        "matched_games": n,
        "applied_filters": applied,
        "summary": summary,
        "recent_form": recent_form,
        "efficiency": efficiency,
        "rank_points": rank_points_full,
        "vs_baseline": vs_baseline,
        "style_tags": style_tags,
        "meta": meta,
    }


def impl_query_games(
    ctx: PrimaryContext,
    *,
    variant: str = "4p",
    date_from: str | None = None,
    date_to: str | None = None,
    rooms: list[str] | None = None,
    ranks: list[int] | None = None,
    last_n_games: int | None = None,
    min_rating: float | None = None,
    max_rating: float | None = None,
    sort_by: str = "time_desc",
    limit: int = 20,
) -> dict[str, Any]:
    raw = _load_dataset(ctx, variant)
    room_labels = _extract_room_labels(raw, variant)
    all_games = raw.get("games") or []
    filtered, applied = filter_games(
        all_games,
        date_from=date_from,
        date_to=date_to,
        rooms=rooms,
        ranks=ranks,
        last_n_games=last_n_games,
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
    is_3p = variant == "3p"
    items = []
    for g in filtered[:capped]:
        row: dict[str, Any] = {
            "uuid": g.get("uuid"),
            "startTime": g.get("startTime"),
            "room": g.get("room"),
            "roomLabel": room_labels.get(g.get("room"), g.get("room")),
            "rank": g.get("rank"),
            "scoreDelta": g.get("scoreDelta"),
            "dan": g.get("dan"),
            "pt": g.get("pt"),
            "paipuUrl": g.get("paipuUrl"),
        }
        if not is_3p:
            row.update(
                {
                    "rating": g.get("rating"),
                    "matchRate": g.get("matchRate"),
                    "agari": g.get("agari"),
                    "houjuu": g.get("houjuu"),
                    "reach": g.get("reach"),
                    "furoHands": g.get("furoHands"),
                    "reportUrl": g.get("reportUrl"),
                }
            )
        items.append(row)

    rank_vals = [g["rank"] for g in filtered if g.get("rank") is not None]
    score_vals = [g["scoreDelta"] for g in filtered if g.get("scoreDelta") is not None]
    slice_summary: dict[str, Any] = {
        "matched_games": len(filtered),
        "avg_rank": _round_opt(float(np.mean(rank_vals)), 3) if rank_vals else None,
        "avg_score_delta": _round_opt(float(np.mean(score_vals)), 1) if score_vals else None,
    }
    if not is_3p:
        ratings = [g["rating"] for g in filtered if g.get("rating") is not None]
        slice_summary["median_rating"] = _round_opt(float(np.median(ratings)), 2) if ratings else None

    if is_3p:
        tbl_lines = ["| 时间 | 房间 | 顺位 | 点差 | pt | 段位 |", "|---|---|---|---|---|---|"]
        for it in items:
            t_short = (it["startTime"] or "")[:16].replace("T", " ")
            sc = f"{it['scoreDelta']:+d}" if isinstance(it["scoreDelta"], (int, float)) else "-"
            pt_s = f"{it['pt']:+.0f}" if isinstance(it["pt"], (int, float)) else "-"
            tbl_lines.append(f"| {t_short} | {it['roomLabel']} | {it['rank']}位 | {sc} | {pt_s} | {_dan_label(it['dan']) or '-'} |")
    else:
        tbl_lines = ["| 时间 | 房间 | 顺位 | 点差 | Rating | 一致率 | 和/铳 |", "|---|---|---|---|---|---|---|"]
        for it in items:
            t_short = (it["startTime"] or "")[:16].replace("T", " ")
            sc = f"{it['scoreDelta']:+d}" if isinstance(it["scoreDelta"], (int, float)) else "-"
            rt = f"{it['rating']:.2f}" if isinstance(it.get("rating"), (int, float)) else "-"
            mr = f"{it['matchRate']:.1f}%" if isinstance(it.get("matchRate"), (int, float)) else "-"
            ah = f"{it.get('agari', '-')}/{it.get('houjuu', '-')}"
            tbl_lines.append(f"| {t_short} | {it['roomLabel']} | {it['rank']}位 | {sc} | {rt} | {mr} | {ah} |")

    applied["min_rating"] = min_rating
    applied["max_rating"] = max_rating
    applied["sort_by"] = sort_key
    meta = _build_meta(
        matched_games=len(filtered),
        imported_at=raw.get("importedAt"),
        last_game=filtered[0].get("startTime") if filtered else None,
    )
    return {
        "formatted_table": "\n".join(tbl_lines) if items else "（无匹配对局）",
        "player": {"name": ctx.player_name, "sapkId": ctx.player_id},
        "variant": variant,
        "total_games_in_dataset": len(all_games),
        "matched_games": len(filtered),
        "returned": len(items),
        "applied_filters": applied,
        "slice_summary": slice_summary,
        "games": items,
        "meta": meta,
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
    room_labels = _extract_room_labels(raw, "4p")
    norm_skills = _normalize_game_skills(target.get("skills"))

    dev_by_kind: dict[str, dict[str, Any]] = {}
    for d in filtered_devs:
        k = (d.get("kind") or "heqie").strip().lower()
        entry = dev_by_kind.setdefault(k, {"label": SKILL_LABELS.get(k, k), "count": 0, "total_q_loss": 0.0})
        entry["count"] += 1
        entry["total_q_loss"] = round(entry["total_q_loss"] + float(d.get("qLoss") or 0.0), 3)

    room_lbl = room_labels.get(target.get("room"), target.get("room"))
    sc_val = target.get("scoreDelta")
    sc_txt = f"{sc_val:+d}" if isinstance(sc_val, (int, float)) else "-"
    card_lines = [
        f"【单局复盘】{_format_short_ts(target.get('startTime'))} | {room_lbl} | {target.get('rank')}位 ({sc_txt}) | Rating {_fmt_num(target.get('rating'), '.2f')} | 一致率 {_fmt_num(target.get('matchRate'), '.2f', '%')}",
        f"局数: {target.get('kyoku', '-')}局 | 和/铳: {target.get('agari', '-')}/{target.get('houjuu', '-')} | 立直/副露: {target.get('reach', '-')}/{target.get('furoHands', '-')} | 偏离手数: {len(filtered_devs)}",
    ]
    if norm_skills:
        sk_parts = [
            f"{v['label']} {_fmt_num(v['match_rate_pct'], '.2f', '%')}(均损{_fmt_num(v['avg_q_loss'], '.4f')})"
            for v in norm_skills.values()
            if v.get("decisions")
        ]
        if sk_parts:
            card_lines.append("四维: " + " | ".join(sk_parts))
    _WIND_CN = {"E": "东·亲", "S": "南", "W": "西", "N": "北"}

    def _ctx_snippet(d: dict[str, Any]) -> str:
        parts: list[str] = []
        if d.get("jikaze"):
            parts.append(_WIND_CN.get(d["jikaze"], d["jikaze"]))
        if d.get("kyokuRank") is not None and d.get("kyokuScore") is not None:
            parts.append(f"{d['kyokuRank']}位 {int(d['kyokuScore']):,}")
        if d.get("dora"):
            parts.append(f"宝牌指示 {d['dora']}")
        if d.get("tilesLeft") is not None:
            parts.append(f"余{int(d['tilesLeft'])}枚")
        if d.get("furiten"):
            parts.append("振听")
        if d.get("oppRiichi"):
            parts.append(f"{d['oppRiichi']}家立直")
        return f" ({' · '.join(parts)})" if parts else ""

    shown_n = min(10, capped, len(filtered_devs))
    for idx, d in enumerate(filtered_devs[:shown_n], 1):
        ql = _fmt_num(d.get("qLoss"), ".3f")
        kyoku_txt = _format_kyoku(d.get("kyoku"), d.get("honba"))
        loc_txt = f"{kyoku_txt} {d.get('junme', '?')}巡" if kyoku_txt else f"{d.get('junme', '?')}巡"
        card_lines.append(
            f"  {idx}. [{d.get('kindLabel') or SKILL_LABELS.get(d.get('kind', ''), '何切')}] "
            f"{loc_txt}{_ctx_snippet(d)} | 实战 {d.get('actual', '')} → 推荐 {d.get('expected', '')} (Q损 {ql})"
        )
    omitted = len(filtered_devs) - shown_n
    if omitted > 0:
        card_lines.append(f"  …其余 {omitted} 手略（详见 deviations）")

    meta = _build_meta(imported_at=raw.get("importedAt"), last_game=target.get("startTime"))
    return {
        "formatted_card": "\n".join(card_lines),
        "player": {"name": ctx.player_name, "sapkId": ctx.player_id},
        "source": source,
        "game": {
            "uuid": target.get("uuid"),
            "startTime": target.get("startTime"),
            "room": target.get("room"),
            "roomLabel": room_lbl,
            "rank": target.get("rank"),
            "scoreDelta": target.get("scoreDelta"),
            "rating": target.get("rating"),
            "matchRate": target.get("matchRate"),
            "matches": target.get("matches"),
            "total_decisions": target.get("total"),
            "kyoku": target.get("kyoku"),
            "agari": target.get("agari"),
            "houjuu": target.get("houjuu"),
            "reach": target.get("reach"),
            "furoHands": target.get("furoHands"),
            "dan": target.get("dan"),
            "pt": target.get("pt"),
            "skills": norm_skills,
            "paipuUrl": target.get("paipuUrl"),
            "reportUrl": target.get("reportUrl"),
        },
        "deviation_by_kind": dev_by_kind,
        "total_deviations": len(filtered_devs),
        "returned": min(len(filtered_devs), capped),
        "deviations": filtered_devs[:capped],
        "meta": meta,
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
    min_q_loss: float | None = None,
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
    room_labels = _extract_room_labels(raw, "4p")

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
            ql = d.get("qLoss")
            if min_q_loss is not None and (ql is None or ql < min_q_loss):
                continue
            item = {
                "uuid": uid,
                "startTime": g.get("startTime"),
                "roomLabel": room_labels.get(g.get("room"), g.get("room")),
                "rank": g.get("rank"),
                "rating": g.get("rating"),
                "reportUrl": g.get("reportUrl"),
                **d,
            }
            item["kind"] = k
            item["kindLabel"] = d.get("kindLabel") or SKILL_LABELS.get(k, k)
            pool.append(item)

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
    applied["min_q_loss"] = min_q_loss

    by_kind: dict[str, dict[str, Any]] = {}
    by_stage = {"early_1_6": 0, "mid_7_12": 0, "late_13_plus": 0}
    total_q_loss = 0.0
    for d in pool:
        k = d["kind"]
        ql_v = float(d.get("qLoss") or 0.0)
        total_q_loss += ql_v
        bk = by_kind.setdefault(k, {"label": SKILL_LABELS.get(k, k), "count": 0, "total_q_loss": 0.0})
        bk["count"] += 1
        bk["total_q_loss"] = round(bk["total_q_loss"] + ql_v, 3)
        jm = d.get("junme")
        if isinstance(jm, int):
            if jm <= 6:
                by_stage["early_1_6"] += 1
            elif jm <= 12:
                by_stage["mid_7_12"] += 1
            else:
                by_stage["late_13_plus"] += 1

    distribution = {
        "total_q_loss": round(total_q_loss, 3),
        "by_kind": by_kind,
        "by_junme_stage": by_stage,
    }
    scope_txt = _scope_label(applied, room_labels, variant="4p")
    list_lines = [
        f"【全局恶手榜】{scope_txt} | 命中 {len(pool)} 手（累计 Q 损 {_fmt_num(distribution['total_q_loss'], '.3f')}）| 展示 Top {min(len(pool), capped)}"
    ]
    _WIND_CN = {"E": "东·亲", "S": "南", "W": "西", "N": "北"}
    for idx, d in enumerate(pool[:capped], 1):
        t_s = (d.get("startTime") or "")[:10]
        ql_s = _fmt_num(d.get("qLoss"), ".3f")
        kyoku_txt = _format_kyoku(d.get("kyoku"), d.get("honba"))
        loc_txt = f"{kyoku_txt} {d.get('junme', '?')}巡" if kyoku_txt else f"{d.get('junme', '?')}巡"
        ctx_parts: list[str] = []
        if d.get("jikaze"):
            ctx_parts.append(_WIND_CN.get(d["jikaze"], d["jikaze"]))
        if d.get("kyokuRank") is not None and d.get("kyokuScore") is not None:
            ctx_parts.append(f"{d['kyokuRank']}位 {int(d['kyokuScore']):,}")
        if d.get("dora"):
            ctx_parts.append(f"宝指 {d['dora']}")
        if d.get("oppRiichi"):
            ctx_parts.append(f"{d['oppRiichi']}家立直")
        ctx_s = f" [{ ' · '.join(ctx_parts) }]" if ctx_parts else ""
        list_lines.append(
            f"{idx}. [{d['kindLabel']}] {t_s} {d.get('roomLabel', '')} {d.get('rank')}位 | "
            f"{loc_txt}{ctx_s} | 实战 {d.get('actual', '')} → 推荐 {d.get('expected', '')} (Q损 {ql_s})"
        )

    meta = _build_meta(
        matched_games=len(filtered),
        imported_at=raw.get("importedAt"),
        last_game=filtered[0].get("startTime") if filtered else None,
    )
    return {
        "formatted_list": "\n".join(list_lines),
        "player": {"name": ctx.player_name, "sapkId": ctx.player_id},
        "matched_games": len(filtered),
        "total_matching_deviations": len(pool),
        "returned": min(len(pool), capped),
        "applied_filters": applied,
        "distribution": distribution,
        "blunders": pool[:capped],
        "meta": meta,
    }


def impl_get_diagnosis(
    ctx: PrimaryContext,
    *,
    date_from: str | None = None,
    date_to: str | None = None,
    rooms: list[str] | None = None,
    ranks: list[int] | None = None,
    last_n_games: int | None = None,
    include_selfcheck: bool = False,
) -> dict[str, Any]:
    raw = _load_dataset(ctx, "4p")
    room_labels = _extract_room_labels(raw, "4p")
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
        k: [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0] for k in ("heqie", "furo", "riichi", "defense")
    }
    for g in filtered:
        sk = g.get("skills") or {}
        for k, vals in sk.items():
            if k in skill_totals and isinstance(vals, list) and len(vals) >= 3:
                d_cnt = float(vals[0] or 0)
                skill_totals[k][0] += d_cnt
                skill_totals[k][1] += float(vals[1] or 0)
                skill_totals[k][2] += float(vals[2] or 0)
                if len(vals) >= 4 and vals[3] is not None:
                    skill_totals[k][3] += d_cnt
                    skill_totals[k][4] += float(vals[3] or 0)
                if len(vals) >= 6:
                    skill_totals[k][5] += float(vals[4] or 0)
                    skill_totals[k][6] += float(vals[5] or 0)

    total_qloss_all = sum(v[2] for v in skill_totals.values())
    skills_summary: dict[str, Any] = {}
    weakest_kind: str | None = None
    worst_avg_qloss = -1.0
    for k, (dec_cnt, match_cnt, qloss_sum, bl_decs, bl_cnt, ov_cnt, un_cnt) in skill_totals.items():
        avg_ql = round(qloss_sum / dec_cnt, 4) if dec_cnt > 0 else None
        entry_sk: dict[str, Any] = {
            "label": SKILL_LABELS[k],
            "decisions": int(dec_cnt),
            "matches": int(match_cnt),
            "match_rate_pct": _pct(match_cnt, dec_cnt),
            "avg_q_loss": avg_ql,
            "total_q_loss": round(qloss_sum, 3),
            "q_loss_share_pct": _pct(qloss_sum, total_qloss_all) if total_qloss_all > 0 else None,
            "blunders": int(bl_cnt) if bl_decs > 0 else None,
            "blunder_decisions": int(bl_decs) if bl_decs > 0 else None,
            "blunder_rate_pct": _pct(bl_cnt, bl_decs) if bl_decs > 0 else None,
        }
        if k in ("furo", "riichi") and bl_decs > 0:
            entry_sk["over_act"] = int(ov_cnt)
            entry_sk["under_act"] = int(un_cnt)
        skills_summary[k] = entry_sk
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

    # 4. 结构化诊断结论（数据驱动，逐条给证据与动作建议）
    findings: list[dict[str, str]] = []
    if weakest_kind:
        ws = skills_summary[weakest_kind]
        findings.append(
            {
                "dimension": f"单手短板·{ws['label']}",
                "severity": "high",
                "evidence": f"{ws['label']}一致率 {_fmt_num(ws['match_rate_pct'], '.2f', '%')}，单手平均 Q 损 {_fmt_num(ws['avg_q_loss'], '.4f')}（占总 Q 损 {_fmt_num(ws['q_loss_share_pct'], '.2f', '%')}）",
                "action": f"优先用 get_top_blunders(kinds=['{weakest_kind}']) 复盘 Top 10 恶手，集中修正{ws['label']}决策。",
            }
        )
    # 总 Q 损占比最高维度（若与 weakest_kind 不同，补充总量视角）
    if total_qloss_all > 0:
        top_share_kind = max(skills_summary.keys(), key=lambda k: skills_summary[k]["total_q_loss"])
        if top_share_kind != weakest_kind and (skills_summary[top_share_kind]["q_loss_share_pct"] or 0) >= 40:
            ts = skills_summary[top_share_kind]
            findings.append(
                {
                    "dimension": f"总失分主因·{ts['label']}",
                    "severity": "medium",
                    "evidence": f"{ts['label']}累计 Q 损 {_fmt_num(ts['total_q_loss'], '.3f')}，占全部失分 {_fmt_num(ts['q_loss_share_pct'], '.2f', '%')}（一致率 {_fmt_num(ts['match_rate_pct'], '.2f', '%')}）",
                    "action": f"尽管单手均损并非最高，但{ts['label']}出手频次高，提升其基础功收益最大。",
                }
            )
    early_r = junme_summary["early_1_6"]["deviation_rate_pct"]
    mid_r = junme_summary["mid_7_12"]["deviation_rate_pct"]
    late_r = junme_summary["late_13_plus"]["deviation_rate_pct"]
    if early_r is not None and mid_r is not None and early_r - mid_r >= 8.0:
        findings.append(
            {
                "dimension": "巡目偏离·序盘",
                "severity": "medium",
                "evidence": f"早巡(1-6)偏离率 {_fmt_num(early_r, '.2f', '%')} 明显高于中巡(7-12) {_fmt_num(mid_r, '.2f', '%')} 与晚巡(13+) {_fmt_num(late_r, '.2f', '%')}",
                "action": "重点检查序盘字牌留切顺序、孤张价值与牌效/打点路线选择。",
            }
        )
    elif late_r is not None and mid_r is not None and late_r - mid_r >= 5.0:
        findings.append(
            {
                "dimension": "巡目偏离·终盘",
                "severity": "medium",
                "evidence": f"晚巡(13+)偏离率 {_fmt_num(late_r, '.2f', '%')} 高于中巡 {_fmt_num(mid_r, '.2f', '%')}",
                "action": "重点复盘终盘攻守切换、弃和兜牌与形式听牌判断。",
            }
        )
    if scored:
        unlucky_n = divergence.get("high_rating_4th_count", 0)
        lucky_n = divergence.get("low_rating_1st_count", 0)
        if unlucky_n >= lucky_n + 4:
            findings.append(
                {
                    "dimension": "运势波动",
                    "severity": "info",
                    "evidence": f"高 Rating 吃四 {unlucky_n} 局 vs 低 Rating 吃一 {lucky_n} 局（中位 Rating {_fmt_num(divergence.get('median_rating'), '.2f')}）",
                    "action": "近期存在一定恶调成分，复盘时应以 Mortal 决策质量而非顺位结果为主要依据。",
                }
            )

    # 5. 可选复用 selfcheck 自查结论（默认关闭，减少噪音）
    sc_report = selfcheck.for_dataset(filtered) if (include_selfcheck and filtered) else None

    scope_txt = _scope_label(applied, room_labels, variant="4p")
    card_lines = [f"【四维诊断】{ctx.player_name} - {scope_txt}（{len(filtered)}战）"]
    for k in ("heqie", "furo", "riichi", "defense"):
        s = skills_summary[k]
        tag = " ★短板" if k == weakest_kind else ""
        card_lines.append(
            f"- {s['label']}: 一致率 {_fmt_num(s['match_rate_pct'], '.2f', '%')} | 均损 {_fmt_num(s['avg_q_loss'], '.4f')} | 累计 Q 损 {_fmt_num(s['total_q_loss'], '.3f')}（占 {_fmt_num(s['q_loss_share_pct'], '.2f', '%')}）{tag}"
        )
    card_lines.append(
        f"巡目偏离: 早(1-6) {_fmt_num(early_r, '.2f', '%')} | 中(7-12) {_fmt_num(mid_r, '.2f', '%')} | 晚(13+) {_fmt_num(late_r, '.2f', '%')}"
    )
    if scored:
        card_lines.append(
            f"过程×结果: 中位 Rating {_fmt_num(divergence.get('median_rating'), '.2f')} | 高分吃四 {divergence.get('high_rating_4th_count')} 局 / 低分吃一 {divergence.get('low_rating_1st_count')} 局"
        )
    if findings:
        card_lines.append("核心发现:")
        for f in findings:
            card_lines.append(f"  · [{f['dimension']}] {f['evidence']} → {f['action']}")

    meta = _build_meta(
        matched_games=len(filtered),
        analyzed_games=len(scored),
        imported_at=raw.get("importedAt"),
        last_game=filtered[0].get("startTime") if filtered else None,
    )
    return {
        "formatted_card": "\n".join(card_lines),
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
        "findings": findings,
        "selfcheck": sc_report,
        "meta": meta,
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
    effective_workers: int | None = None

    for line in log_text.splitlines():
        m = _STEP_RE.search(line)
        if m:
            step_index = int(m.group(1))
            step_total = int(m.group(2))
            step_title = m.group(3).strip()
        rm = _ROUND_RE.search(line)
        if rm:
            retry_round = int(rm.group(1))
        wm = _WORKERS_RE.search(line)
        if wm:
            val = wm.group(1) or wm.group(2)
            if val and val.isdigit():
                effective_workers = int(val)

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
        "effective_workers": effective_workers,
        "issues": issues,
    }


def impl_preview_sync(ctx: PrimaryContext, *, include_3p: bool = True) -> dict[str, Any]:
    if ctx.player_id is None:
        raise ValueError("未在本地 default.json 或 .env 中检测到主号 ID。")

    paipu_4p = batch.read_rows(ctx.data_dir / "paipu_list.csv")
    done_4p = batch.done_uuids(ctx.data_dir)
    local_unscored = [r for r in paipu_4p if r["uuid"] not in done_4p]
    paipu_3p = batch.read_rows(ctx.data_dir / "paipu_list_3p.csv") if include_3p else []

    deltas_4p = sync.discover_mode_deltas(ctx.player_id, ctx.data_dir, "4p")
    deltas_3p = sync.discover_mode_deltas(ctx.player_id, ctx.data_dir, "3p") if include_3p else []
    inc_4p = [d["mode"] for d in deltas_4p]
    inc_3p = [d["mode"] for d in deltas_3p]

    remote_new_4p = sum(d["delta"] for d in deltas_4p if isinstance(d.get("delta"), int))
    remote_new_3p = sum(d["delta"] for d in deltas_3p if isinstance(d.get("delta"), int))
    has_fallback_4p = any(d.get("fallback") for d in deltas_4p)
    total_to_score = len(local_unscored) + remote_new_4p
    recommended_workers = batch.resolve_workers(total_to_score, batch.AUTO_WORKERS) if total_to_score > 0 else 0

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
    est_total_rmb = round(total_to_score * (EST_COST_POINTS_PER_GAME / 1000.0), 2)

    def _fmt_deltas(items: list[dict[str, Any]]) -> str:
        if not items:
            return "无新增"
        parts = []
        for d in items:
            if d.get("fallback"):
                parts.append(f"{d['room_label']}(探测兜底:{d.get('reason')})")
            else:
                parts.append(f"{d['room_label']}(+{d['delta']}, {d['local']}→{d['remote']})")
        return "、".join(parts)

    bal_txt = (
        f"¥{balance_info['balance_rmb']}（约可评 {balance_info['est_remaining_games']} 局）"
        if "balance_rmb" in balance_info
        else ("查询失败" if balance_info.get("error") else "未配置")
    )
    lines = [
        f"【同步预估】{ctx.player_name}",
        f"四麻本地：{len(paipu_4p)} 局（已评 {len(done_4p)} / 未评 {len(local_unscored)}）| 远端新增：{_fmt_deltas(deltas_4p)}",
    ]
    if include_3p:
        lines.append(f"三麻本地：{len(paipu_3p)} 局 | 远端新增：{_fmt_deltas(deltas_3p)}（三麻免费不扣费）")
    lines.append(
        f"预计需评分：{total_to_score} 局（预估 ¥{est_total_rmb:.2f}）| 建议并发：{recommended_workers or 1} 进程 | YesCaptcha 余额：{bal_txt}"
    )

    return {
        "formatted_summary": "\n".join(lines),
        "player": {"name": ctx.player_name, "sapkId": ctx.player_id},
        "local_4p_total": len(paipu_4p),
        "local_4p_scored": len(done_4p),
        "local_4p_unscored": len(local_unscored),
        "local_3p_total": len(paipu_3p) if include_3p else None,
        "remote_incremental_modes_4p": inc_4p,
        "remote_incremental_modes_3p": inc_3p if include_3p else None,
        "remote_deltas_4p": deltas_4p,
        "remote_deltas_3p": deltas_3p if include_3p else None,
        "remote_new_games_4p": remote_new_4p,
        "remote_new_games_3p": remote_new_3p if include_3p else None,
        "total_estimated_games_to_score": total_to_score,
        "recommended_workers": recommended_workers,
        "cost_estimate": {
            "per_game_rmb": 0.03,
            "local_unscored_rmb": est_local_rmb,
            "total_estimated_rmb": est_total_rmb,
            "has_fallback_rooms": has_fallback_4p,
            "note": "总费用已含本地未评与远端可统计的四麻新增局数；三麻同步免费。"
            if not has_fallback_4p
            else "部分四麻房间探测失败按兜底处理，实际新增局数可能略高于预估。",
        },
        "yescaptcha": balance_info,
        "active_sync_job": _active_job_summary(),
        "meta": _build_meta(),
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
        enriched_active = dict(active)
        aj_id = active.get("job_id")
        if aj_id:
            aj_meta_path = JOBS_DIR / f"{aj_id}.json"
            aj_log_path = JOBS_DIR / f"{aj_id}.log"
            if aj_meta_path.exists():
                try:
                    aj_meta = json.loads(aj_meta_path.read_text(encoding="utf-8"))
                    enriched_active["elapsed_sec"] = round(
                        max(0.0, time.time() - float(aj_meta.get("started_ts") or time.time())), 1
                    )
                except (OSError, ValueError):
                    pass
            if aj_log_path.exists():
                try:
                    aj_log = aj_log_path.read_text(encoding="utf-8", errors="replace")
                    aj_diag = diagnose_sync_log(aj_log, None, 0)
                    enriched_active["stage"] = {
                        "index": aj_diag["step_index"],
                        "total": aj_diag["step_total"],
                        "title": aj_diag["step_title"],
                        "retry_round": aj_diag["retry_round"],
                    }
                except OSError:
                    pass
        return {
            "formatted_summary": f"【同步拦截】任务 {aj_id} 仍在运行中（阶段：{enriched_active.get('stage', {}).get('title', '运行中')}，已耗时 {enriched_active.get('elapsed_sec', '?')}s），请先通过 get_sync_status 查看进度。",
            "started": False,
            "reason": "已有同步任务正在运行，为避免重复扣费与浏览器冲突，已阻止并发启动。",
            "active_job": enriched_active,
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
    base_paipu_3p = len(batch.read_rows(ctx.data_dir / "paipu_list_3p.csv"))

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
        "baseline_paipu_3p": base_paipu_3p,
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

    workers_desc = "自动动态分档(上限3)" if workers_mode == "auto" else f"手动 {safe_workers} 进程"
    return {
        "formatted_summary": (
            f"【同步已启动】job_id={job_id} | mode={m} | 含三麻={'是' if include_3p else '否'} | "
            f"并发={workers_desc} | 重试={safe_rounds}轮"
            + (f" | 限额={safe_limit}局" if safe_limit > 0 else "")
        ),
        "started": True,
        "job_id": job_id,
        "mode": m,
        "include_3p": bool(include_3p),
        "workers": safe_workers,
        "workers_mode": workers_mode,
        "rounds": safe_rounds,
        "limit": safe_limit,
        "baseline": {"paipu_4p": base_paipu, "scored_4p": base_done, "paipu_3p": base_paipu_3p},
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
        return {
            "formatted_status": "【同步进度】本地尚无同步任务记录。",
            "found": False,
            "message": "本地尚无同步任务记录。",
        }

    meta_path = JOBS_DIR / f"{target_id}.json"
    log_path = JOBS_DIR / f"{target_id}.log"
    if not meta_path.exists():
        return {
            "formatted_status": f"【同步进度】找不到任务记录：{target_id}",
            "found": False,
            "job_id": target_id,
            "message": f"找不到任务记录：{target_id}",
        }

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
    cur_paipu_3p = len(batch.read_rows(ctx.data_dir / "paipu_list_3p.csv"))

    exit_code = meta.get("exit_code")
    if meta.get("cancelled"):
        diag = {
            "status": "cancelled",
            "step_index": 0,
            "step_total": 0,
            "step_title": "已手动中止",
            "retry_round": None,
            "effective_workers": None,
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

    newly_crawled_4p = max(0, cur_paipu - int(meta.get("baseline_paipu_4p") or 0))
    newly_scored_4p = max(0, cur_done - int(meta.get("baseline_scored_4p") or 0))
    base_3p = meta.get("baseline_paipu_3p")
    newly_crawled_3p = max(0, cur_paipu_3p - int(base_3p)) if base_3p is not None else None
    stage_str = (
        f"[{diag['step_index']}/{diag['step_total']}] {diag['step_title']}"
        if diag["step_total"]
        else diag["step_title"]
    )
    eff_w = diag.get("effective_workers")
    w_str = f" | 并发 {eff_w}" if eff_w else ""
    p3_str = f" | 三麻 +{newly_crawled_3p}" if newly_crawled_3p else ""
    stall_str = " [疑似卡死]" if stalled else ""
    formatted_status = (
        f"[{diag['status']}]{stall_str} {target_id} ({meta.get('mode')}) | {stage_str}{w_str} | "
        f"四麻 {cur_done}/{cur_paipu}（+{newly_scored_4p}评 / 余{missing_now}）{p3_str} | 耗时 {max(0.0, elapsed_sec):.0f}s"
    )

    return {
        "formatted_status": formatted_status,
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
        "workers_mode": meta.get("workers_mode"),
        "workers_requested": meta.get("workers"),
        "effective_workers": eff_w,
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
            "newly_crawled": newly_crawled_4p,
            "newly_scored": newly_scored_4p,
        },
        "progress_3p": {
            "paipu_total": cur_paipu_3p,
            "newly_crawled": newly_crawled_3p,
        }
        if meta.get("include_3p")
        else None,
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
            "展示规范遵循「先底板、再解说」（绝不锁死只贴模板）："
            "状态与同步工具先原样输出 formatted_summary/formatted_status，下方再按需补充状态简评或异常提醒；"
            "战绩总览与四维诊断先原样输出 formatted_card 作为首屏底板（勿重排为重复大表），并在下方结合结构化数据补充关键洞察与建议；"
            "明细/单局/恶手榜在用户要清单或速览时先贴 formatted_* 再做点评，专项分析或归因追问时按结构化字段自由展开。"
        ),
    )

    @mcp.tool(
        description=(
            "查看主号四麻/三麻局数、Mortal 评分覆盖率、更新时间、数据对账及同步任务状态。"
            "展示规范：先原样输出首字段 formatted_summary，下方按需补 1-2 句状态简评或异常/未评提醒，勿重排为长表。"
        )
    )
    def get_status() -> str:
        return json.dumps(impl_get_status(resolve_primary_context()), ensure_ascii=False, indent=2)

    @mcp.tool(
        description=(
            "获取主号战绩总览（均顺、顺位、Rating、牌效率、段位与安定段），支持 date_from/date_to、rooms、ranks、last_n_games 筛选。"
            "展示规范：泛查先原样输出首字段 formatted_card（勿重拆成大表），再在下方补 2-4 句关键洞察与走势分析；对比追问可自由展开。"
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
            "按时间/房间/顺位/近N局/Rating筛选对局，支持 sort_by（time/rating/score 的 _asc/_desc）排序，返回切片汇总与表格。"
            "展示规范：看明细先直贴首字段 formatted_table 并在下方简评走势；归因总结可按 games 与 slice_summary 自由分析。"
        )
    )
    def query_games(
        variant: str = "4p",
        date_from: str | None = None,
        date_to: str | None = None,
        rooms: list[str] | None = None,
        ranks: list[int] | None = None,
        last_n_games: int | None = None,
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
            last_n_games=last_n_games,
            min_rating=min_rating,
            max_rating=max_rating,
            sort_by=sort_by,
            limit=limit,
        )
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool(
        description=(
            "读取单局四麻全量 Mortal 逐手偏离复盘，按 Q 损降序。uuid 可传具体值或 'latest'/'worst_rating'/'best_rating'；kinds 筛 heqie/furo/riichi/defense。"
            "展示规范：单局速览先贴首字段 formatted_card，再结合 deviations 做战术点评；专项追问可自由展开。"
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
            "跨局全局恶手榜（全量 mortal_decisions.csv 按 Q 损排序），附类型/巡目分布。支持时间/房间/顺位/近N局/kinds/junme/min_q_loss 筛选。"
            "展示规范：看榜单先直贴首字段 formatted_list 并在下方归类分析；错因归纳可按 distribution 与 blunders 自由展开。"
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
        min_q_loss: float | None = None,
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
            min_q_loss=min_q_loss,
            limit=limit,
        )
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool(
        description=(
            "获取四维画像（何切/副露/立直/防守一致率与Q损占比）、巡目偏离、过程×结果背离与建议（默认不含自查表，需时传 include_selfcheck=true）。"
            "展示规范：泛查先原样输出首字段 formatted_card（勿重抄大表），再在下方结合短板补充针对性分析与改进建议。"
        )
    )
    def get_diagnosis(
        date_from: str | None = None,
        date_to: str | None = None,
        rooms: list[str] | None = None,
        ranks: list[int] | None = None,
        last_n_games: int | None = None,
        include_selfcheck: bool = False,
    ) -> str:
        res = impl_get_diagnosis(
            resolve_primary_context(),
            date_from=date_from,
            date_to=date_to,
            rooms=rooms,
            ranks=ranks,
            last_n_games=last_n_games,
            include_selfcheck=include_selfcheck,
        )
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool(
        description=(
            "同步前免费预估（不花钱、不启浏览器）：探测牌谱屋四麻/三麻新增、统计未评分缺口、查 YesCaptcha 余额并估费。"
            "展示规范：先原样输出首字段 formatted_summary，下方按需补充余额/费用/兜底房间提醒与同步建议。"
        )
    )
    def preview_sync(include_3p: bool = True) -> str:
        res = impl_preview_sync(resolve_primary_context(), include_3p=include_3p)
        return json.dumps(res, ensure_ascii=False, indent=2)

    @mcp.tool(
        description=(
            "后台异步启动主号同步并立即返回 job_id（含互斥锁防重扣）。mode: full/crawl_only/score_only/rebuild_only；workers=0 自动分档(上限3)，手动上限4。"
            "展示规范：先原样输出首字段 formatted_summary，下方提示用 get_sync_status 查进度即可，勿展开基线明细。"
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
            "查询同步任务进度（阶段、已完成/待跑数、重试、卡死检测、脱敏日志与对账）。job_id 省略查最近一次；cancel=true 可中止。"
            "展示规范：先原样输出首字段 formatted_status，下方结合进度、issues 或对账告警给出简短解读与建议，勿整段复读日志。"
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
