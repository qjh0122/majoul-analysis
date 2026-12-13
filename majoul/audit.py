"""数据对齐审计：把「数据有没有缺、产物和源对不对得上」变成一条可重复的命令。

单独跑一次性的检查脚本解决不了下次更新：每次抓完新牌谱都要重新人肉比对一遍，
迟早漏。这里检查的是跨层不变量——uuid 集合、逐字段一致性、派生字段口径——
而不是某一张表自己的内部格式（那个由各自的生产命令保证）。

终局点数与牌谱屋记录差 1000 的局只作为提醒：牌谱屋展示的是雀魂官方结算点数
（part_point_1），终局流局时场上立直供托归一位；mjai_log 事件链不记录这一步。
这个字段不进 dataset，属于已知口径差异。
"""

from __future__ import annotations

import argparse
import csv
import json
from dataclasses import dataclass, field
from pathlib import Path

from . import rankpts
from .config import DATA_ROOT, WEB_DIR


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warns: list[str] = field(default_factory=list)
    facts: list[str] = field(default_factory=list)

    def error(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warns.append(msg)

    def fact(self, msg: str) -> None:
        self.facts.append(msg)

    @property
    def ok(self) -> bool:
        return not self.errors

    def text(self) -> str:
        lines = ["=== 数据对齐审计 ===", ""]
        lines += [f"  {x}" for x in self.facts]
        if self.warns:
            lines += ["", f"提醒 {len(self.warns)} 项："]
            lines += [f"  · {x}" for x in self.warns[:10]]
            if len(self.warns) > 10:
                lines.append(f"  · … 另有 {len(self.warns) - 10} 项")
        if self.errors:
            lines += ["", f"错误 {len(self.errors)} 项："]
            lines += [f"  ✗ {x}" for x in self.errors[:10]]
            if len(self.errors) > 10:
                lines.append(f"  ✗ … 另有 {len(self.errors) - 10} 项")
        lines += ["", "结论：" + ("全部对齐" if self.ok else f"发现 {len(self.errors)} 处不对齐")]
        return "\n".join(lines)


def _rows(path: Path) -> tuple[list[str], list[dict]]:
    if not path.exists():
        return [], []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return reader.fieldnames or [], [r for r in reader if r.get("uuid")]


def default_data_dir() -> Path:
    """data/ 下若只有一个带牌谱清单的玩家目录，就直接用它。"""
    if (DATA_ROOT / "paipu_list.csv").exists():
        return DATA_ROOT
    if DATA_ROOT.exists():
        subs = [
            p for p in sorted(DATA_ROOT.iterdir())
            if p.is_dir() and p.name != "sample" and (p / "paipu_list.csv").exists()
        ]
        if len(subs) == 1:
            return subs[0]
    return DATA_ROOT


def audit(data_dir: Path = DATA_ROOT, dataset: Path | None = None) -> Report:
    rep = Report()
    dataset = dataset or WEB_DIR / "data" / "dataset.json"

    names = {
        "牌谱清单": "paipu_list.csv",
        "评分结果": "mortal_results.csv",
        "牌效率": "mortal_stats.csv",
        "逐手偏离": "mortal_decisions.csv",
        "巡目统计": "mortal_junme.csv",
    }
    tables = {label: _rows(data_dir / name)[1] for label, name in names.items()}
    paipu = {r["uuid"]: r for r in tables["牌谱清单"]}
    if not paipu:
        rep.error(f"找不到牌谱清单：{data_dir / 'paipu_list.csv'}")
        return rep
    rep.fact(f"牌谱清单 {len(paipu)} 局")

    # 集合完整性：每一层都应是主表的子集。逐手表按 uuid 多条属正常，只比较集合。
    for label, rows in tables.items():
        if label == "牌谱清单":
            continue
        ids = {r["uuid"] for r in rows}
        missing = len(set(paipu) - ids)
        orphan = len(ids - set(paipu))
        if missing:
            rep.error(f"{label} 缺 {missing} 局")
        if orphan:
            rep.error(f"{label} 有 {orphan} 条孤儿 uuid")
        if not missing and not orphan:
            rep.fact(f"{label} {len(ids)}/{len(paipu)} 覆盖 ✓")

    # 四维决策画像：文件存在时核对全量覆盖，缺失时给提醒（兼容旧数据夹具）
    skills_path = data_dir / "mortal_skills.csv"
    if skills_path.exists():
        sk_ids = {r["uuid"] for r in _rows(skills_path)[1]}
        sk_miss = len(set(paipu) - sk_ids)
        sk_orphan = len(sk_ids - set(paipu))
        if sk_miss:
            rep.error(f"四维画像 缺 {sk_miss} 局")
        if sk_orphan:
            rep.error(f"四维画像 有 {sk_orphan} 条孤儿 uuid")
        if not sk_miss and not sk_orphan:
            rep.fact(f"四维画像 {len(sk_ids)}/{len(paipu)} 覆盖 ✓")
    elif tables["逐手偏离"]:
        rep.warn("缺少 mortal_skills.csv（四维决策画像），运行 python -m majoul decisions --refresh 可免费补齐")

    results = {r["uuid"]: r for r in tables["评分结果"]}
    stats = {r["uuid"]: r for r in tables["牌效率"]}

    def _as_int(val) -> int | None:
        try:
            return int(val)
        except (TypeError, ValueError):
            return None

    # 数值一致性：顺位必须完全对上；点数差 1000 是已知的立棒口径差异
    score_gap = []
    for uuid, p in paipu.items():
        pr, ps = _as_int(p.get("rank")), _as_int(p.get("score"))
        if pr is None or ps is None:
            rep.error(f"{uuid} 牌谱清单缺少有效顺位或点数：rank={p.get('rank')!r} score={p.get('score')!r}")
            continue
        if uuid in stats:
            sr, ss = _as_int(stats[uuid].get("final_rank")), _as_int(stats[uuid].get("final_score"))
            if sr != pr:
                rep.error(f"{uuid} 顺位不一致：stats={stats[uuid]['final_rank']} paipu={p['rank']}")
            if ss is not None:
                gap = ss - ps
                if gap:
                    score_gap.append((uuid, gap))
            if (_as_int(stats[uuid].get("kyokus")) or 0) <= 0:
                rep.error(f"{uuid} 牌效率没有局数")
    if score_gap:
        gaps = {g for _, g in score_gap}
        rep.warn(
            f"{len(score_gap)} 局终局点数与牌谱屋记录不一致（差额 {sorted(gaps)}），"
            "终局流局立棒归一位所致（雀魂结算含、mjai_log 不含）"
        )
    else:
        rep.fact("牌效率顺位与点数全部一致 ✓")

    # 巡目统计：偏离数不能大于决策数，否则「偏离率」会超过 100%
    for row in tables["巡目统计"]:
        d, v = int(row["decisions"]), int(row["deviations"])
        if d <= 0 or v < 0 or v > d:
            rep.error(f"巡目统计异常：{row['uuid']} 第{row['junme']}巡 {v}/{d}")
            break
    else:
        rep.fact("巡目统计分子/分母全部合法 ✓")

    # 产物与源逐字段核对
    if not dataset.exists():
        rep.error(f"找不到 {dataset}")
        return rep
    payload = json.loads(dataset.read_text(encoding="utf-8"))
    games = payload.get("games") or []
    if len(games) != len(paipu):
        rep.error(f"dataset games {len(games)} 局，牌谱清单 {len(paipu)} 局")
    by_uuid = {g["uuid"]: g for g in games}
    if set(by_uuid) != set(paipu):
        rep.error(f"dataset 与牌谱清单的 uuid 集合不一致")

    checks = {
        "startTime": lambda g, p: g["startTime"] and g["startTime"][:10].replace("-", "/") == p["start_time"][:10].replace("-", "/"),
        "room": lambda g, p: g["room"] == p["room"],
        "rank": lambda g, p: g["rank"] == _as_int(p.get("rank")),
        "scoreDelta": lambda g, p: _as_int(p.get("score")) is not None and g["scoreDelta"] == _as_int(p.get("score")) - 25000,
        "dan": lambda g, p: g["dan"] == (p["dan"] or None),
        "rating": lambda g, p: g["rating"] == (float(results[g["uuid"]]["rating"]) if g["uuid"] in results and results[g["uuid"]]["rating"] else None),
    }
    for uuid, g in by_uuid.items():
        p = paipu.get(uuid)
        if not p:
            continue
        for key, ok in checks.items():
            if not ok(g, p):
                rep.error(f"dataset {uuid} 的 {key} 与源不一致：{g.get(key)!r} vs {p.get(key)!r}")
                break

    # 派生段位字段：与牌谱屋公开公式复算对照
    scores = rankpts.game_scores(games)
    for g in games:
        parts = rankpts.dan_parts(g["dan"]) if g["dan"] else None
        if not parts:
            if g.get("pt") is not None or g.get("danScore") is not None:
                rep.error(f"{g['uuid']} 无段位却带了 pt/danScore")
            continue
        expected_pt = rankpts.delta_point(
            {"room": g["room"], "rank": g["rank"], "scoreDelta": g["scoreDelta"]}, *parts
        )
        if g.get("pt") != expected_pt:
            rep.error(f"{g['uuid']} pt={g.get('pt')} 公式复算={expected_pt}")
            continue
        if g.get("danStart") != rankpts.starting_point(*parts) or g.get("danMax") != rankpts.max_point(*parts):
            rep.error(f"{g['uuid']} 段边界与段位代码不符")
        if g.get("danScore") != scores.get(g["uuid"]):
            rep.error(f"{g['uuid']} danScore 与逐段累积不符")
    if not rep.errors:
        rep.fact(f"dataset {len(games)} 局逐字段与源一致，pt/danScore 公式复算 ✓")

    # 基准表覆盖当前用到全部四麻南场房间与段位（牌谱屋 DATA 页只提供四麻南场，不含东场）
    baseline = payload.get("baseline") or {}
    rooms = baseline.get("rooms") or {}
    for room in {g["room"] for g in games}:
        if room.endswith(" East"):
            continue
        if room not in rooms:
            rep.error(f"基准表缺房间 {room}")
    for dan in {g["dan"] for g in games if g.get("dan")}:
        present = any(dan in dans for dans in rooms.values())
        if not present:
            rep.error(f"基准表缺段位 {dan}")
    if not rep.errors:
        rep.fact(f"基准表覆盖 {len(rooms)} 个房间与全部段位 ✓")
    return rep


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m majoul audit", description="检查数据源与 dataset 是否对齐")
    ap.add_argument("--data-dir", type=Path, default=None)
    ap.add_argument("--dataset", type=Path, default=None)
    args = ap.parse_args(argv)

    rep = audit(args.data_dir or default_data_dir(), args.dataset)
    print(rep.text())
    return 0 if rep.ok else 1
