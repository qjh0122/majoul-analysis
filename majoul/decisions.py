"""从 Mortal 报告 JSON 提取「偏离最优解」的逐手摘要 + 巡目统计。

报告 JSON 的 ``review.kyokus[].entries`` 里每一条都是一次真实决策：
``junme``（巡目）、``state.tehai``（手牌）、``actual``（本人打法）、
``expected``（Mortal 首选）、``is_equal``、以及每个候选动作的 q_value / prob。

这里存**全量**偏离，不在抓取阶段截断。曾经的「每局只留 confidence 最高的 3 条」
是为了压体积，代价是巡目分布变成了按置信度采样的偏样——想画「第几巡最容易走偏」
就必须先有全量。截断改到 dataset 层：进 dataset.json 的仍然只有 3 条，是为了控制
载荷，而不是为了控制口径。

同一趟还顺带统计每个巡目的决策数与偏离数（``mortal_junme.csv``）。偏离率的分母
必须是**决策数**，不是「局数」也不是「被保留的偏离条数」，否则早巡决策多、晚巡
决策少的天然差异会直接变成一条假的趋势。

取的是静态报告 JSON，不过验证码、不消耗代解额度。
"""

from __future__ import annotations

import argparse
import csv
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

from . import fetchcache
from .reports import report_json_url

# 与 reports.py 同理：Session 按线程各持一个，不跨线程共用
_local = threading.local()


def _session() -> requests.Session:
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
    return _local.session

FIELDS = [
    "uuid", "kyoku", "honba", "junme",
    "tehai", "actual", "expected", "confidence", "q_loss", "kind", "shanten",
    "dora", "jikaze", "kyoku_rank", "kyoku_score", "opp_riichi",
    "fuuros", "tiles_left", "furiten", "candidates",
]
# 巡目统计表：junme → 决策数 / 偏离数
JUNME_FIELDS = ["uuid", "junme", "decisions", "deviations"]
# 四维决策画像：kind → 决策数 / 一致数 / Q 损和 / 恶手数(q_loss>=0.15) / 过鸣(过立) / 漏鸣(漏立)
SKILL_FIELDS = [
    "uuid", "kind", "decisions", "matches", "q_loss_sum",
    "blunders", "over_act", "under_act",
]
SKILL_KINDS = ("heqie", "furo", "riichi", "defense")
_CALL_TYPES = {"chi", "pon", "daiminkan", "kakan", "ankan"}
BLUNDER_Q_LOSS = 0.15


def action_text(action: dict) -> str:
    """把 mjai 动作压成一行中文，避免把原始 JSON 直接丢给读者。"""
    kind = action.get("type") or "-"
    pai = action.get("pai") or ""
    names = {
        "dahai": "打", "pon": "碰", "chi": "吃", "daiminkan": "大明杠",
        "ankan": "暗杠", "kakan": "加杠", "reach": "立直",
        "tsumo": "自摸", "hora": "和了", "ryukyoku": "流局", "none": "过",
    }
    if kind == "dahai":
        return f"打 {pai}{'（摸切）' if action.get('tsumogiri') else ''}"
    return f"{names.get(kind, kind)} {pai}".strip()


_WINDS = ("E", "S", "W", "N")


def _kyoku_contexts(doc: dict, seat: int | None) -> list[dict]:
    """从 mjai_log 提取每一小局的场况上下文（立直巡目、宝牌指示牌、自风、开局顺位与点数）。"""
    out: list[dict] = []
    ctx: dict | None = None
    tsumo = 0
    for ev in doc.get("mjai_log") or []:
        t = ev.get("type")
        if t == "start_kyoku":
            if ctx is not None:
                out.append(ctx)
            tsumo = 0
            oya = ev.get("oya")
            scores = ev.get("scores") or []
            jikaze = ""
            kyoku_score: int | str = ""
            kyoku_rank: int | str = ""
            if seat is not None:
                if isinstance(oya, int):
                    jikaze = _WINDS[(seat - oya) % 4]
                if isinstance(scores, list) and len(scores) == 4 and 0 <= seat < 4:
                    my_sc = int(scores[seat])
                    kyoku_score = my_sc
                    kyoku_rank = 1 + sum(
                        1 for idx, sc in enumerate(scores)
                        if int(sc) > my_sc or (int(sc) == my_sc and idx < seat)
                    )
            dora_m = (ev.get("dora_marker") or "").strip()
            ctx = {
                "opp_reach_turns": [],
                "opp_reached_actors": set(),
                "self_r": None,
                "dora_events": [(0, dora_m)] if dora_m else [],
                "jikaze": jikaze,
                "kyoku_score": kyoku_score,
                "kyoku_rank": kyoku_rank,
            }
        elif ctx is None:
            continue
        elif t == "tsumo" and ev.get("actor") == seat:
            tsumo += 1
        elif t == "dora":
            m = (ev.get("dora_marker") or "").strip()
            if m:
                ctx["dora_events"].append((tsumo, m))
        elif t == "reach_accepted":
            actor = ev.get("actor")
            # reach_accepted 发生在某家打牌之后：若此时本人已摸过 k 次牌（tsumo=k），
            # 本人下一次决策对应的 0-based junme 正好是 k（此前已打完 0..k-1 巡）
            turn = tsumo
            if actor == seat and ctx["self_r"] is None:
                ctx["self_r"] = turn
            elif actor != seat and actor not in ctx["opp_reached_actors"]:
                ctx["opp_reached_actors"].add(actor)
                ctx["opp_reach_turns"].append(turn)
        elif t == "end_kyoku":
            out.append(ctx)
            ctx = None
    if ctx is not None:
        out.append(ctx)
    return out


def _action_key(action: dict) -> tuple:
    return (
        action.get("type") or "",
        action.get("pai") or "",
        tuple(action.get("consumed") or ()),
    )


def _q_loss(entry: dict, details: list[dict]) -> float:
    """计算真实 EV/Q 值损失：best_q - actual_q（≥ 0）。"""
    if entry.get("is_equal") or not details:
        return 0.0
    best_q = details[0].get("q_value")
    if best_q is None:
        return 0.0
    actual_k = _action_key(entry.get("actual") or {})
    actual_q = None
    for item in details:
        if _action_key(item.get("action") or {}) == actual_k:
            actual_q = item.get("q_value")
            break
    if actual_q is None:
        # 极少数低概率动作未完整列出，退回候选末尾作下界估计
        actual_q = details[-1].get("q_value")
    if actual_q is None:
        return 0.0
    return round(max(0.0, float(best_q) - float(actual_q)), 4)


def _classify(entry: dict, details: list[dict], opp_reached: bool, self_reached: bool) -> str:
    """将单步决策互斥归入四类：riichi / furo / defense / heqie。"""
    types = {
        (item.get("action") or {}).get("type")
        for item in details
    }
    types.add((entry.get("actual") or {}).get("type"))
    types.add((entry.get("expected") or {}).get("type"))
    if "reach" in types:
        return "riichi"
    if types & _CALL_TYPES:
        return "furo"
    shanten = int(entry.get("shanten") or 0)
    if opp_reached and not self_reached and shanten >= 1:
        return "defense"
    return "heqie"


def _encode_fuuros(fuuros: list[dict] | None) -> str:
    """把 state.fuuros 压成紧凑字符串（如 ``pon:*P,P,P;chi:*6m,5mr,7m``），* 标记鸣入/加杠牌。"""
    if not fuuros:
        return ""
    groups: list[str] = []
    for f in fuuros:
        if not isinstance(f, dict):
            continue
        t = (f.get("type") or "").strip()
        if not t:
            continue
        pai = (f.get("pai") or "").strip()
        consumed = [str(c).strip() for c in (f.get("consumed") or []) if str(c).strip()]
        if t == "ankan":
            tiles = consumed
        elif t == "kakan":
            prev_pai = (f.get("previous_pon_pai") or pai).strip()
            if len(consumed) == 2 and pai and prev_pai:
                tiles = [f"*{pai}", f"*{prev_pai}", *consumed]
            elif pai:
                tiles = [f"*{pai}", *consumed]
            else:
                tiles = consumed
        else:
            tiles = [f"*{pai}", *consumed] if pai else consumed
        if tiles:
            groups.append(f"{t}:{','.join(tiles)}")
    return ";".join(groups)


def _encode_candidates(details: list[dict] | None, top_n: int = 3) -> str:
    """提取前 N 个候选动作的概率与相对首选 ΔQ（如 ``打 2p|85.0|0.000;打 4p|10.0|-0.600``）。"""
    if not details:
        return ""
    best_q = details[0].get("q_value")
    parts: list[str] = []
    for item in details[:top_n]:
        if not isinstance(item, dict):
            continue
        lbl = action_text(item.get("action") or {})
        prob = round(float(item.get("prob") or 0.0) * 100.0, 1)
        qv = item.get("q_value")
        dq = round(float(qv) - float(best_q), 3) if (qv is not None and best_q is not None) else 0.0
        if dq == 0:
            dq = 0.0
        parts.append(f"{lbl}|{prob:.1f}|{dq:.3f}")
    return ";".join(parts)


def derive(doc: dict) -> dict:
    """返回 ``{"deviations": [...], "junme": [...], "skills": [...]}``。

    ``review.kyokus[].entries`` 全部属于 ``player_id`` 本人的决策：
    ``last_actor`` 是上一手动作的触发者（自摸回合为本人，吃/碰/大明杠判断为他家），
    绝不能按 ``last_actor != seat`` 过滤，否则会丢掉全部鸣牌决策。
    """
    seat = doc.get("player_id")
    review = doc.get("review") or {}
    deviations: list[dict] = []
    # 巡目 → [决策数, 偏离数]；决策数含未偏离的，否则算不出「率」
    tally: dict[int, list[int]] = {}
    # 四维决策画像：kind → [决策数, 一致数, Q损和, 恶手数, 过鸣/过立, 漏鸣/漏立]
    skill_tally: dict[str, list] = {k: [0, 0, 0.0, 0, 0, 0] for k in SKILL_KINDS}
    contexts = _kyoku_contexts(doc, seat)

    for k_idx, kyoku in enumerate(review.get("kyokus") or []):
        kctx = contexts[k_idx] if k_idx < len(contexts) else None
        self_r = kctx["self_r"] if kctx else None
        opp_turns = kctx["opp_reach_turns"] if kctx else []
        dora_events = kctx["dora_events"] if kctx else []
        for entry in kyoku.get("entries") or []:
            raw_junme = int(entry.get("junme") or 0)
            junme = raw_junme + 1
            details = entry.get("details") or []
            is_equal = bool(entry.get("is_equal"))
            if not is_equal and not details:
                # 没有候选项算不出置信度，不计入偏离；分母也不该算它
                continue
            cell = tally.setdefault(junme, [0, 0])
            cell[0] += 1

            opp_riichi = sum(1 for t in opp_turns if raw_junme >= t)
            opp_reached = opp_riichi > 0
            self_reached = self_r is not None and raw_junme >= self_r
            kind = _classify(entry, details, opp_reached, self_reached)
            sc = skill_tally[kind]
            sc[0] += 1
            if is_equal:
                sc[1] += 1
                continue

            loss = _q_loss(entry, details)
            sc[2] += loss
            if loss >= BLUNDER_Q_LOSS:
                sc[3] += 1
            act_obj = entry.get("actual") or {}
            exp_obj = entry.get("expected") or {}
            act_t = act_obj.get("type") or ""
            exp_t = exp_obj.get("type") or ""
            if kind == "furo":
                if (act_t in _CALL_TYPES) and (exp_t not in _CALL_TYPES):
                    sc[4] += 1
                elif (exp_t in _CALL_TYPES) and (act_t not in _CALL_TYPES):
                    sc[5] += 1
            elif kind == "riichi":
                if act_t == "reach" and exp_t != "reach":
                    sc[4] += 1
                elif exp_t == "reach" and act_t != "reach":
                    sc[5] += 1

            cell[1] += 1
            conf = float(details[0].get("prob") or 0)
            st_obj = entry.get("state") or {}
            tehai = st_obj.get("tehai") or []
            dora_str = " ".join(m for t, m in dora_events if raw_junme >= t)
            raw_tl = entry.get("tiles_left")
            raw_ft = entry.get("at_furiten")
            deviations.append(
                {
                    "uuid": "",  # 由调用方填
                    "kyoku": int(kyoku.get("kyoku") or 0),
                    "honba": int(kyoku.get("honba") or 0),
                    "junme": junme,
                    "tehai": " ".join(tehai),
                    "actual": action_text(act_obj),
                    "expected": action_text(exp_obj),
                    "confidence": round(conf, 4),
                    "q_loss": loss,
                    "kind": kind,
                    "shanten": int(entry.get("shanten") or 0),
                    "dora": dora_str,
                    "jikaze": kctx["jikaze"] if kctx else "",
                    "kyoku_rank": kctx["kyoku_rank"] if kctx else "",
                    "kyoku_score": kctx["kyoku_score"] if kctx else "",
                    "opp_riichi": opp_riichi,
                    "fuuros": _encode_fuuros(st_obj.get("fuuros")),
                    "tiles_left": int(raw_tl) if raw_tl is not None and str(raw_tl) != "" else "",
                    "furiten": (1 if raw_ft else 0) if raw_ft is not None else "",
                    "candidates": _encode_candidates(details),
                }
            )

    junme = [[j, d, v] for j, (d, v) in sorted(tally.items()) if d > 0]
    skills = [
        [k, d, m, round(ql, 4), bl, ov, un]
        for k, (d, m, ql, bl, ov, un) in skill_tally.items()
        if d > 0
    ]
    return {"deviations": deviations, "junme": junme, "skills": skills}


def fetch(session: requests.Session, url: str) -> dict | None:
    """取逐手偏离与巡目。原始 JSON 走进程内缓存，和 reports 共用一次下载。"""
    doc = fetchcache.download(session, url)
    return derive(doc) if doc else None


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return [row for row in csv.DictReader(handle) if row.get("uuid")]


# 核心必选列：缺核心列时才视为旧 schema；场况上下文（dora/jikaze 等）为可选增强列，
# mjai 静态 JSON 约 15 天后会过期 404，绝不能因新增可选列而删掉本地已保存的历史行。
_CORE_FIELDS = {
    "uuid", "kyoku", "honba", "junme",
    "tehai", "actual", "expected", "confidence", "q_loss", "kind", "shanten",
}


def upgrade_header(path: Path, fields: list[str]) -> bool:
    """若已有 CSV 缺少新增可选列，原子重写表头并保留全部历史行（不删数据）。"""
    if not path.exists() or path.stat().st_size == 0:
        return False
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        header = list(reader.fieldnames or [])
        if set(fields).issubset(set(header)):
            return False
        rows = list(reader)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp, path)
    return True


def append_rows(path: Path, fields: list[str], data: list[dict]) -> None:
    if not data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    upgrade_header(path, fields)
    new = not path.exists() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        if new:
            writer.writeheader()
        writer.writerows(data)


def done_uuids(path: Path) -> set[str]:
    """表头缺核心字段时返回空集合；缺可选场况列时保留已有 uuid，避免误删 404 过期历史。"""
    if not path.exists():
        return set()
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        header = set(reader.fieldnames or [])
        if not _CORE_FIELDS.issubset(header):
            return set()
        return {row["uuid"] for row in reader if row.get("uuid")}


def _write_merged(path: Path, fields: list[str], existing: list[dict], fresh: list[dict]) -> None:
    """按 uuid 合并写回：新取回的 uuid 覆盖旧行，404 过期未取回的旧行完整保留。"""
    if not fresh:
        return
    fresh_ids = {r["uuid"] for r in fresh if r.get("uuid")}
    merged = [r for r in existing if r.get("uuid") not in fresh_ids] + fresh
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(merged)
    os.replace(tmp, path)


def run(data_dir: Path, *, workers: int = 4, limit: int = 0, refresh: bool = False) -> int:
    results = read_csv(data_dir / "mortal_results.csv")
    if not results:
        raise SystemExit(f"找不到 {data_dir / 'mortal_results.csv'}，先跑 review")

    out = data_dir / "mortal_decisions.csv"
    out_junme = data_dir / "mortal_junme.csv"
    out_skills = data_dir / "mortal_skills.csv"
    existing = read_csv(out)
    existing_junme = read_csv(out_junme)
    existing_skills = read_csv(out_skills)
    done = done_uuids(out)
    merging = False
    if refresh or (existing and not done) or (done and not out_skills.exists()):
        # 不再预删旧表：mjai 静态 JSON 约 15 天后会过期 404，仅覆盖本次成功重取的 uuid，保留过期历史行
        merging = bool(existing)
        done = set()
        print("安全重取模式：仅覆盖成功取回的对局，404 过期历史行将保留", flush=True)

    todo = [r for r in results if r["uuid"] not in done and report_json_url(r.get("report_url"))]
    if limit:
        todo = todo[:limit]

    print(f"总评分 {len(results)}  已取过 {len(done)}  本次待取 {len(todo)}", flush=True)
    if not todo:
        return 0

    started = time.time()
    rows: list[dict] = []
    junme_rows: list[dict] = []
    skill_rows: list[dict] = []
    ok = 0

    def work(row: dict) -> tuple[str, dict] | None:
        url = report_json_url(row.get("report_url"))
        if not url:
            return None
        got = fetch(_session(), url)
        return (row["uuid"], got) if got is not None else None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for n, item in enumerate(pool.map(work, todo), 1):
            if item:
                uuid, got = item
                deviations = got["deviations"]
                if deviations:
                    rows.extend({**d, "uuid": uuid} for d in deviations)
                else:
                    # 这局没有偏离（is_equal 全为 true）。写一行占位，否则它的 uuid
                    # 永远进不了已完成集合，每次重跑都会再抓一遍这个 JSON。
                    # 占位用 junme=-1 标记：真实 junme 从 1 起，kyoku=0 却是合法的东一局，
                    # 拿 kyoku 当标记会把东一局的真实决策一起误删。
                    rows.append({field: "" for field in FIELDS} | {"uuid": uuid, "junme": -1})
                # 巡目与四维技能统计每局都写：零偏离局的分母同样是有效数据
                junme_rows.extend(
                    {"uuid": uuid, "junme": j, "decisions": d, "deviations": v}
                    for j, d, v in got["junme"]
                )
                skill_rows.extend(
                    {
                        "uuid": uuid,
                        "kind": k,
                        "decisions": d,
                        "matches": m,
                        "q_loss_sum": ql,
                        "blunders": bl,
                        "over_act": ov,
                        "under_act": un,
                    }
                    for k, d, m, ql, bl, ov, un in got.get("skills") or []
                )
                ok += 1
            if n % 100 == 0:
                rate = n / max(1e-9, time.time() - started) * 60
                print(f"  [{n}/{len(todo)}] {rate:.0f} 局/分", flush=True)

    out.parent.mkdir(parents=True, exist_ok=True)
    if merging:
        _write_merged(out, FIELDS, existing, rows)
        _write_merged(out_junme, JUNME_FIELDS, existing_junme, junme_rows)
        _write_merged(out_skills, SKILL_FIELDS, existing_skills, skill_rows)
    else:
        append_rows(out, FIELDS, rows)
        append_rows(out_junme, JUNME_FIELDS, junme_rows)
        append_rows(out_skills, SKILL_FIELDS, skill_rows)

    print(
        f"\n完成：成功 {ok}/{len(todo)} 局，写入 {len(rows)} 条偏离、"
        f"{len(junme_rows)} 条巡目、{len(skill_rows)} 条技能统计，用时 {(time.time() - started) / 60:.1f} 分 → {out}",
        flush=True,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    from .config import Settings

    ap = argparse.ArgumentParser(
        prog="python -m majoul decisions",
        description="从报告 JSON 提取逐手偏离与巡目统计（不消耗代解额度）",
    )
    ap.add_argument("--data-dir", type=Path, default=None)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--refresh", action="store_true", help="清空旧表并全量重取（口径变化后使用）")
    args = ap.parse_args(argv)

    settings = Settings.load(data_dir=args.data_dir)
    return run(
        settings.data_dir,
        workers=max(1, args.workers),
        limit=args.limit,
        refresh=args.refresh,
    )
