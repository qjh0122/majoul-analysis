"""把抓取清单与评分结果合并成前端消费的 ``dataset.json``。

约定：

* 以 uuid 为键做左连接，清单为主表。没有评分的局照样保留（``rating`` 为 null），
  报表里它们仍计入顺位与收支，只是不参与评分相关图表——覆盖率逐步上升时
  页面不会出现断层。
* 读取时容忍正在被写入的文件：无法解析的行直接跳过，不加文件锁。
* 输出带 ``schemaVersion`` 与 ``sourceHash``，便于判断数据是否变化。
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import numpy as np
from scipy import stats

from . import __version__, rankpts, reports, selfcheck
from .config import MODEL_TAG, ROOT, Settings
from .util import num

ROOM_LABEL = {
    "Throne": "王座间",
    "Jade": "玉之间",
    "Gold": "金之间",
    "Throne East": "王座间（东）",
    "Jade East": "玉之间（东）",
    "Gold East": "金之间（东）",
}

DEFAULT_OUT = ROOT / "web" / "data" / "dataset.json"
# 合成数据的默认落点。放在 build/ 而不是 web/data/：那里是线上主数据集的位置，
# 照 README 的快速开始跑一遍就会把它覆盖掉，且样例会带着 .env 里的真实 ID。
SAMPLE_OUT = ROOT / "build" / "dataset-sample.json"
SAMPLE_NAME = "示例玩家"

# 每局进 dataset 的偏离条数。复盘视图是「按局看几手」，多了反而看不过来；
# CSV 里保留全量，巡目统计的分母靠它。
DECISIONS_PER_GAME = 3


# ── 读取 ────────────────────────────────────────────────────

def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows: list[dict] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for raw in csv.DictReader(handle):
            if raw.get("uuid"):
                rows.append(raw)
    return rows


def to_float(value) -> float | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def to_int(value) -> int | None:
    f = to_float(value)
    return int(f) if f is not None else None


def normalize_time(value: str | None) -> str | None:
    if not value:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(value.strip(), fmt).isoformat()
        except ValueError:
            continue
    return None


def load_results(data_dir: Path) -> dict[str, dict]:
    """主结果 + 并发分片，按 uuid 取最后一个有评分的版本。"""
    results: dict[str, dict] = {}
    for path in [data_dir / "mortal_results.csv", *sorted(data_dir.glob("mortal_results_*.csv"))]:
        for row in read_csv(path):
            if row.get("rating"):
                results[row["uuid"]] = row
    return results


def load_stats(data_dir: Path) -> dict[str, dict]:
    """牌效率统计（``majoul reports`` 的产物）。缺文件时返回空表，不影响其它字段。"""
    return {row["uuid"]: row for row in read_csv(data_dir / "mortal_stats.csv")}


def load_decisions(data_dir: Path) -> dict[str, list[dict]]:
    """逐手偏离摘要（``majoul decisions`` 的产物）。这里读的是**全量**。

    全量只用于巡目统计与复盘排序，进 dataset 的每局仍然截到 3 条——控制载荷，
    不是控制口径。两款需求分开，才不会为了省字节把统计也一起改偏。
    """
    out: dict[str, list[dict]] = {}
    for row in read_csv(data_dir / "mortal_decisions.csv"):
        # junme=-1 是「这局没有偏离」的占位行，只用来标记已处理，不进前端。
        # 不能用 kyoku=0 当标记——那是合法的东一局。
        if to_int(row.get("junme")) == -1:
            continue
        out.setdefault(row["uuid"], []).append(
            {
                "kyoku": to_int(row.get("kyoku")),
                "honba": to_int(row.get("honba")),
                "junme": to_int(row.get("junme")),
                "tehai": row.get("tehai") or "",
                "actual": row.get("actual") or "",
                "expected": row.get("expected") or "",
                "confidence": to_float(row.get("confidence")),
                "qLoss": to_float(row.get("q_loss")),
                "kind": (row.get("kind") or "").strip(),
                "shanten": to_int(row.get("shanten")),
                "dora": (row.get("dora") or "").strip(),
                "jikaze": (row.get("jikaze") or "").strip(),
                "kyokuRank": to_int(row.get("kyoku_rank")),
                "kyokuScore": to_int(row.get("kyoku_score")),
                "oppRiichi": to_int(row.get("opp_riichi")) or 0,
                "fuuros": (row.get("fuuros") or "").strip(),
                "tilesLeft": to_int(row.get("tiles_left")),
                "furiten": bool(to_int(row.get("furiten"))),
                "candidates": (row.get("candidates") or "").strip(),
            }
        )
    return out


def load_junme(data_dir: Path) -> dict[str, list[list[int]]]:
    """巡目统计：``uuid → [[巡目, 决策数, 偏离数], ...]``。

    分母是决策数，不是局数。早巡每一步都在做选择、晚巡可能整巡只摸切一次，
    用局数当分母会把「决策密度」的差异读成「偏离倾向」。
    """
    by_uuid: dict[str, dict[int, list[int]]] = {}
    for row in read_csv(data_dir / "mortal_junme.csv"):
        junme = to_int(row.get("junme"))
        decisions = to_int(row.get("decisions"))
        deviations = to_int(row.get("deviations"))
        if junme is None or not decisions:
            continue
        by_uuid.setdefault(row["uuid"], {})[junme] = [junme, decisions, deviations or 0]
    return {u: [m[j] for j in sorted(m)] for u, m in by_uuid.items()}



def load_skills(data_dir: Path) -> dict[str, dict[str, list]]:
    """四维决策画像：``uuid → {kind: [决策数, 一致数, Q损和, (可选)恶手数, 过鸣/过立, 漏鸣/漏立]}``。"""
    out: dict[str, dict[str, list]] = {}
    for row in read_csv(data_dir / "mortal_skills.csv"):
        kind = (row.get("kind") or "").strip()
        d = to_int(row.get("decisions"))
        m = to_int(row.get("matches"))
        ql = to_float(row.get("q_loss_sum"))
        if not kind or not d:
            continue
        bl = to_int(row.get("blunders"))
        ov = to_int(row.get("over_act"))
        un = to_int(row.get("under_act"))
        if bl is not None:
            out.setdefault(row["uuid"], {})[kind] = [
                d, m or 0, round(ql or 0.0, 4), bl, ov or 0, un or 0,
            ]
        else:
            out.setdefault(row["uuid"], {})[kind] = [d, m or 0, round(ql or 0.0, 4)]
    return out


def load_games(data_dir: Path) -> list[dict]:
    results = load_results(data_dir)
    stats = load_stats(data_dir)
    decisions = load_decisions(data_dir)
    junme = load_junme(data_dir)
    skills = load_skills(data_dir)
    games: list[dict] = []

    for row in read_csv(data_dir / "paipu_list.csv"):
        uuid = row["uuid"]
        res = results.get(uuid, {})
        eff = stats.get(uuid, {})
        room = (row.get("room") or "").strip()
        score = to_int(row.get("score"))
        dan = (row.get("dan") or "").strip() or None
        # 每局的 pt 与所在小段的起/满分都算好再发下去：前端按筛选重算时
        # 只做「挑局 + 累加」，不重复实现牌谱屋公式
        parts = rankpts.dan_parts(dan) if dan else None
        game_for_pt = {"room": room, "rank": to_int(row.get("rank")),
                       "scoreDelta": (score - 25000) if score is not None else None}
        games.append(
            {
                "uuid": uuid,
                "startTime": normalize_time(row.get("start_time")),
                "room": room,
                "rank": to_int(row.get("rank")),
                # 终局点数减去起手 25000，才是这一局实际的输赢。
                # 终局点数本身不再单独输出：它与这个字段只差一个常数，留着必然有人误用。
                "scoreDelta": (score - 25000) if score is not None else None,
                "rating": to_float(res.get("rating")),
                "matchRate": to_float(res.get("match_rate")),
                "matches": to_int(res.get("matches")),
                "total": to_int(res.get("total")),
                # 牌效率计数：来自报告 JSON，缺这一层时全为 None，前端按缺失处理
                "kyoku": to_int(eff.get("kyokus")),
                "agari": to_int(eff.get("agari")),
                "tsumo": to_int(eff.get("tsumo")),
                "houjuu": to_int(eff.get("houjuu")),
                "ryukyoku": to_int(eff.get("ryukyoku")),
                "reach": to_int(eff.get("reach")),
                "furo": to_int(eff.get("furo")),
                "furoHands": to_int(eff.get("furo_hands")),
                # 复盘用：优先按真实 EV/Q 值损失排序（缺 qLoss 时退回 confidence），每局留 Top 3。
                # 只在进载荷时截断——CSV 里是全量，巡目统计要用它做分母。
                "decisions": sorted(
                    decisions.get(uuid, []),
                    key=lambda d: (-(d["qLoss"] if d.get("qLoss") is not None else -1.0), -(d["confidence"] or 0)),
                )[:DECISIONS_PER_GAME],
                # 巡目维度：[[巡目, 决策数, 偏离数], ...]，随筛选条件在前端重新聚合
                "junme": junme.get(uuid, []),
                # 四维决策画像：{heqie/furo/riichi/defense: [决策数, 一致数, Q损和]}
                "skills": skills.get(uuid) or None,
                "winPts": to_int(eff.get("agari_points")),
                "dealPts": to_int(eff.get("houjuu_points")),
                # A 档细分指标：从 reports.DETAIL_FIELDS 蛇形列名转成前端 camelCase，
                # 字段名只在一处定义，免得后端加了列前端漏接
                **{
                    reports.snake_to_camel(k): to_int(eff.get(k))
                    for k in reports.DETAIL_FIELDS
                },
                # 段位代码（St1 / Ma3 …）与同桌三家的平均段位序数
                "dan": dan,
                # 本局段位点、所在小段的起始分与升段线；dan 缺失时为 null
                "pt": rankpts.delta_point(game_for_pt, *parts) if parts else None,
                "danStart": rankpts.starting_point(*parts) if parts else None,
                "danMax": rankpts.max_point(*parts) if parts else None,
                "oppDan": to_float(row.get("opp_dan")),
                "paipuUrl": row.get("paipu_url"),
                "reportUrl": res.get("report_url"),
            }
        )

    games.sort(key=lambda g: g["startTime"] or "", reverse=True)
    return games


# ── 派生统计 ────────────────────────────────────────────────

def build_rating_bins(games: list[dict], nbins: int | None = None) -> dict:
    """Rating 等频分箱 × 顺位，并给出 Spearman 秩相关。

    刻意不做「按 rating 排序后滚动求均值再回归」：排序破坏了样本独立性，
    窗口大小一换结论就会翻转。分箱不假设线性，也能直接看出每箱样本量。

    注意：这个函数只用于命令行自检，结果不进 dataset.json。页面上要按筛选条件
    实时重算分箱，所以报表层有自己的实现；这里保留一份 scipy 版本，是为了在
    数据变化时能对一下数，避免前端那套手写秩相关悄悄跑偏。
    """
    scored = [g for g in games if g["rating"] is not None and g["rank"] in (1, 2, 3, 4)]
    n = len(scored)
    if n < 12:
        return {"bins": [], "spearman": None, "n": n}

    k = nbins or (6 if n >= 60 else 4)
    ordered = sorted(scored, key=lambda g: g["rating"])
    bins = []
    for group in np.array_split(np.arange(n), k):
        subset = [ordered[i] for i in group]
        rs = [g["rating"] for g in subset]
        rk = [g["rank"] for g in subset]
        bins.append(
            {
                "lo": num(min(rs), 1),
                "hi": num(max(rs), 1),
                "label": f"{min(rs):.0f}–{max(rs):.0f}",
                "n": len(subset),
                "meanRank": num(np.mean(rk), 3),
                "medianRank": num(np.median(rk), 2),
                "q1": num(np.percentile(rk, 25), 2),
                "q3": num(np.percentile(rk, 75), 2),
                "minRank": int(min(rk)),
                "maxRank": int(max(rk)),
            }
        )

    rho, p = stats.spearmanr([g["rating"] for g in scored], [g["rank"] for g in scored])
    return {"bins": bins, "spearman": {"rho": num(rho, 3), "p": num(p, 6), "n": n}}


def load_baseline() -> dict | None:
    """牌谱屋公开段位基准（``majoul baseline`` 的产物）。缺文件时前端降级隐藏该卡。"""
    from .config import WEB_DIR

    path = WEB_DIR / "data" / "baseline.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def build(games: list[dict], player_name: str, player_id: int | None) -> dict:
    analyzed = [g for g in games if g["rating"] is not None]
    payload_games = json.dumps(games, ensure_ascii=False, sort_keys=True)
    source_hash = hashlib.sha1(payload_games.encode("utf-8")).hexdigest()[:12]

    # 段内分按 uuid 补进拷贝，不改入参——否则同一份数据重复 build 会得到不同的
    # sourceHash（第一次调用给 games 加了字段，第二次序列化就变了）
    scores = rankpts.game_scores(games)
    games = [{**g, "danScore": scores[g["uuid"]]} if g.get("uuid") in scores else g for g in games]

    return {
        # 1.3：每局新增 pt / danStart / danMax / danScore，rankPoints 带公式常量，
        #      供前端按筛选条件重算段位页（1.2 加了 junme）
        "schemaVersion": "1.3",
        "generator": f"majoul {__version__}",
        "player": {"name": player_name, "sapkId": player_id},
        # 模型与房间名提到顶层：逐局重复 500 遍既不省事，也让「改映射要改两份」
        "model": MODEL_TAG,
        "rooms": ROOM_LABEL,
        # 牌谱屋 DATA 页的段位聚合值，不是本人测量，也不含个人数据
        "baseline": load_baseline(),
        # 段位点走势与安定段位：按牌谱屋公开公式从终局点数+顺位反推，不额外抓取
        "rankPoints": rankpts.build(games),
        "importedAt": datetime.now().isoformat(timespec="seconds"),
        "sourceHash": source_hash,
        "stats": {
            "total": len(games),
            "analyzed": len(analyzed),
            "firstGame": games[-1]["startTime"] if games else None,
            "lastGame": games[0]["startTime"] if games else None,
        },
        "games": games,
        # 只保留前端算不出来的东西。汇总统计与分箱都由报表层按筛选条件实时计算，
        # 放进载荷就是两套实现，迟早对不上。
        "insights": {"selfcheck": selfcheck.for_dataset(games)},
    }


def run(settings: Settings, *, out: Path = DEFAULT_OUT, print_check: bool = True) -> Path:
    games = load_games(settings.data_dir)
    if not games:
        raise SystemExit(
            f"{settings.data_dir} 下没有 paipu_list.csv。先运行 `python -m majoul crawl`，"
            "或用 `python -m majoul sample` 生成合成数据。"
        )

    payload = build(games, settings.player_name, settings.player_id)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    stats = payload["stats"]
    print(f"总局数 {stats['total']}  已分析 {stats['analyzed']}  未分析 {stats['total'] - stats['analyzed']}")
    print(f"时间范围 {stats['firstGame']} → {stats['lastGame']}")
    print(f"输出 {out}（{out.stat().st_size / 1024:.0f} KB）", flush=True)

    # 用 scipy 复核一次 ρ，供对照页面上的手写实现；不写进产物
    bins = build_rating_bins(games)
    if bins.get("spearman"):
        sp = bins["spearman"]
        print(f"参考：Rating × 顺位 Spearman ρ = {sp['rho']}（p = {sp['p']}, n = {sp['n']}）", flush=True)

    if print_check:
        print("\n" + selfcheck.format_report(selfcheck.analyze(games)), flush=True)
    return out


def is_sample_dir(data_dir: Path) -> bool:
    """数据目录是不是 ``majoul sample`` 生成的。"""
    return "sample" in Path(data_dir).name.lower()


def default_out(settings: Settings, *, primary_id: int | None = None) -> Path:
    """按数据目录推断输出路径。

    - 合成数据 → ``build/dataset-sample.json``，永远不碰 ``web/data/``
    - 别人的数据集 → ``web/data/dataset-<ID>.json``
    - 主账号 → ``web/data/dataset.json``
    """
    if is_sample_dir(settings.data_dir):
        return SAMPLE_OUT
    if settings.player_id and settings.player_id != primary_id:
        return ROOT / "web" / "data" / f"dataset-{settings.player_id}.json"
    return DEFAULT_OUT


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m majoul dataset", description="生成 dataset.json")
    ap.add_argument("--data-dir", type=Path, default=None, help="牌谱与评分所在目录")
    ap.add_argument("--out", type=Path, default=None, help="输出路径，省略时按数据目录推断")
    ap.add_argument("--player-name", default=None, help="报表上显示的玩家名")
    # 多份数据集时每份属于不同玩家：不显式给 ID 会退回到 .env 里那个，
    # 于是别人的 dataset 也会写着同一个 sapkId
    ap.add_argument("--player-id", type=int, default=None, help="牌谱屋玩家 ID（写入 dataset 供页面显示）")
    ap.add_argument("--quiet", action="store_true", help="不打印自查结论")
    args = ap.parse_args(argv)

    settings = Settings.load(
        data_dir=args.data_dir, player_name=args.player_name, player_id=args.player_id
    )
    if is_sample_dir(settings.data_dir):
        # 合成数据没有真实账号：既不写 .env 里的 ID，也不用真实昵称
        settings = replace(
            settings,
            player_id=None,
            player_name=args.player_name or SAMPLE_NAME,
        )
    out = args.out or default_out(settings, primary_id=Settings.load().player_id)
    run(settings, out=out, print_check=not args.quiet)
    return 0
