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
    "tehai", "actual", "expected", "confidence", "shanten",
]
# 巡目统计表：junme → 决策数 / 偏离数
JUNME_FIELDS = ["uuid", "junme", "decisions", "deviations"]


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


def derive(doc: dict) -> dict:
    """返回 ``{"deviations": [...], "junme": [[巡目, 决策数, 偏离数], ...]}``。

    两个列表都只统计本人的决策：``last_actor`` 是「这一步轮到谁做决定」，
    同桌的偏离再多也和本人无关。
    """
    seat = doc.get("player_id")
    review = doc.get("review") or {}
    deviations: list[dict] = []
    # 巡目 → [决策数, 偏离数]；决策数含未偏离的，否则算不出「率」
    tally: dict[int, list[int]] = {}

    for kyoku in review.get("kyokus") or []:
        for entry in kyoku.get("entries") or []:
            if entry.get("last_actor") != seat:
                continue
            junme = int(entry.get("junme") or 0) + 1
            cell = tally.setdefault(junme, [0, 0])
            cell[0] += 1
            if entry.get("is_equal"):
                continue
            details = entry.get("details") or []
            if not details:
                # 没有候选项算不出置信度，不计入偏离；分母也不该算它
                cell[0] -= 1
                continue
            cell[1] += 1
            conf = float(details[0].get("prob") or 0)
            tehai = ((entry.get("state") or {}).get("tehai") or [])
            deviations.append(
                {
                    "uuid": "",  # 由调用方填
                    "kyoku": int(kyoku.get("kyoku") or 0),
                    "honba": int(kyoku.get("honba") or 0),
                    "junme": junme,
                    "tehai": " ".join(tehai),
                    "actual": action_text(entry.get("actual") or {}),
                    "expected": action_text(entry.get("expected") or {}),
                    "confidence": round(conf, 4),
                    "shanten": int(entry.get("shanten") or 0),
                }
            )

    junme = [[j, d, v] for j, (d, v) in sorted(tally.items()) if d > 0]
    return {"deviations": deviations, "junme": junme}


def fetch(session: requests.Session, url: str) -> dict | None:
    """取逐手偏离与巡目。原始 JSON 走进程内缓存，和 reports 共用一次下载。"""
    doc = fetchcache.download(session, url)
    return derive(doc) if doc else None


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return [row for row in csv.DictReader(handle) if row.get("uuid")]


def append_rows(path: Path, fields: list[str], data: list[dict]) -> None:
    if not data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        if new:
            writer.writeheader()
        writer.writerows(data)


def run(data_dir: Path, *, workers: int = 4, limit: int = 0, refresh: bool = False) -> int:
    results = read_csv(data_dir / "mortal_results.csv")
    if not results:
        raise SystemExit(f"找不到 {data_dir / 'mortal_results.csv'}，先跑 review")

    out = data_dir / "mortal_decisions.csv"
    out_junme = data_dir / "mortal_junme.csv"
    if refresh:
        # 口径变了（比如从「每局 3 条」改成全量）必须重取，否则旧行永远留在表里
        out.unlink(missing_ok=True)
        out_junme.unlink(missing_ok=True)
        print("已清空旧的逐手表，全量重取", flush=True)

    done = {row["uuid"] for row in read_csv(out)}
    todo = [r for r in results if r["uuid"] not in done and report_json_url(r.get("report_url"))]
    if limit:
        todo = todo[:limit]

    print(f"总评分 {len(results)}  已取过 {len(done)}  本次待取 {len(todo)}", flush=True)
    if not todo:
        return 0

    started = time.time()
    rows: list[dict] = []
    junme_rows: list[dict] = []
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
                # 巡目统计每局都写：零偏离局的分母同样是有效数据
                junme_rows.extend(
                    {"uuid": uuid, "junme": j, "decisions": d, "deviations": v}
                    for j, d, v in got["junme"]
                )
                ok += 1
            if n % 100 == 0:
                rate = n / max(1e-9, time.time() - started) * 60
                print(f"  [{n}/{len(todo)}] {rate:.0f} 局/分", flush=True)

    def append(path: Path, fields: list[str], data: list[dict]) -> None:
        new = not path.exists()
        with path.open("a", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            if new:
                writer.writeheader()
            writer.writerows(data)

    out.parent.mkdir(parents=True, exist_ok=True)
    append(out, FIELDS, rows)
    append(out_junme, JUNME_FIELDS, junme_rows)

    print(
        f"\n完成：成功 {ok}/{len(todo)} 局，写入 {len(rows)} 条偏离、"
        f"{len(junme_rows)} 条巡目统计，用时 {(time.time() - started) / 60:.1f} 分 → {out}",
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
