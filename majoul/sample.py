"""生成一份合成数据集，用于在没有真实牌谱时跑通流程。

仓库里不放真实对局：那些数据含账号 ID 与可回溯的报告链接。但空仓库又没法验证
报表是否正常，所以这里按真实数据的统计特征造一份假的——局数、房间分布、顺位分布、
rating 与一致率的量级都对得上，生成的图表看起来就是正常报表。

数据全部由固定种子生成，每次结果一致；``uuid`` 以 ``sample-`` 开头，一眼能认出。
"""

from __future__ import annotations

import argparse
import csv
import random
from datetime import datetime, timedelta
from pathlib import Path

from .config import DATA_ROOT

FIELDS_PAIPU = ["uuid", "paipu_url", "start_time", "score", "rank", "room", "dan", "opp_dan"]
FIELDS_RESULT = [
    "uuid", "start_time", "score", "rank", "room",
    "rating", "match_rate", "matches", "total", "paipu_url", "report_url",
]
FIELDS_STATS = [
    "uuid", "kyokus", "agari", "tsumo", "houjuu", "ryukyoku", "reach", "furo", "furo_hands",
    "agari_points", "houjuu_points", "final_score", "final_rank",
    # A 档细分：列名与 reports.DETAIL_FIELDS 一致。合成数据也要填，否则「统计」页
    # 三个子页签全是 0，看起来像功能坏了——而 CI 的端到端正是跑这份数据。
    "seat", "reach_agari", "reach_houjuu", "reach_declare_houjuu", "reach_ryukyoku", "reach_first", "reach_chase",
    "reach_chased", "reach_income", "reach_expense", "reach_junme_sum", "agari_junme_sum",
    "agari_reach", "agari_furo", "houjuu_hands", "houjuu_reach", "houjuu_furo", "houjuu_to_reach",
    "houjuu_to_furo", "furo_agari", "furo_houjuu", "furo_ryukyoku", "bombed", "bombed_pts",
    "ura_win", "ura_hit", "max_honba",
    "oya_kyokus", "oya_agari", "oya_houjuu", "oya_win_pts", "oya_deal_pts",
]
FIELDS_DECISIONS = [
    "uuid", "kyoku", "honba", "junme", "tehai", "actual", "expected",
    "confidence", "q_loss", "kind", "shanten",
    "dora", "jikaze", "kyoku_rank", "kyoku_score", "opp_riichi",
    "fuuros", "tiles_left", "furiten", "candidates",
]
FIELDS_JUNME = ["uuid", "junme", "decisions", "deviations"]
FIELDS_SKILLS = [
    "uuid", "kind", "decisions", "matches", "q_loss_sum",
    "blunders", "over_act", "under_act",
]
TILES = ["1m", "2m", "3m", "4m", "5m", "6m", "7m", "8m", "9m", "1p", "3p", "4p", "6p", "7p", "2s", "4s", "5s", "7s", "8s", "E", "S", "W", "P", "F"]

ROOMS = [("Jade", 0.82), ("Gold", 0.15), ("Throne", 0.03)]
# 段位等级：与 crawl.py 的 DAN_BASE 一致，但这里单独写一份，避免 sample 依赖 selenium
DAN_LADDER = ["Ex2", "Ms1", "Ms2", "Ms3", "St1"]
DAN_BASE = {"Cl": 1, "Ex": 4, "Ms": 7, "St": 10}
RANK_WEIGHTS = [0.31, 0.26, 0.23, 0.20]
# 与真实分布对齐：一位平均终局约 43300（即 +18300），四位约 7700（即 −17300）。
# 一位区间若给到 +48000 会把合成数据的安定段位推到圣9 以上，失去演示意义。
SCORE_RANGES = {1: (5000, 32000), 2: (0, 12000), 3: (-12000, 0), 4: (-28000, -8000)}


def _fake_uuid(rng: random.Random, day: datetime, index: int) -> str:
    """``sample-`` 前缀 + 日期 + 十六进制，一眼能认出不是真实牌谱。"""
    hexes = f"{index:08x}" + "".join(rng.choice("0123456789abcdef") for _ in range(24))
    return f"sample-{day:%y%m%d}-{hexes[:8]}-{hexes[8:12]}-{hexes[12:16]}-{hexes[20:32]}"


def _pick(rng: random.Random, n: int, p: float) -> int:
    """从 n 次里按概率 p 抽中几次。

    单局只有 1–4 次立直，直接 round(n*p) 会几乎全落成 0（0.14×2 = 0），
    统计页就会显示「立直后放铳 2%」这种真实数据里不存在的形态。
    """
    return sum(1 for _ in range(max(0, n)) if rng.random() < p)


def _fake_stats(rng: random.Random, rank: int, score: int) -> dict:
    """造一份与顺位相称的牌效率计数，保证能跑通报表里依赖它的那张卡。

    只保证内部自洽（和了 + 放铳 ≤ 局数、自摸 ≤ 和了、点数与顺位同向），
    不追求与真实分布的精细吻合。
    """
    kyokus = rng.randint(8, 14)
    agari = max(0, min(kyokus - 1, round(kyokus * min(0.45, max(0.06, rng.gauss(0.24, 0.06))))))
    houjuu = max(0, min(kyokus - agari, round(kyokus * min(0.35, max(0.02, rng.gauss(0.13, 0.05))))))
    tsumo = round(agari * min(0.8, max(0.15, rng.gauss(0.4, 0.15))))
    ryukyoku = max(0, kyokus - agari - houjuu - rng.randint(0, 2))
    reach = round(kyokus * min(0.4, max(0.02, rng.gauss(0.18, 0.06))))
    furo = round(kyokus * min(0.45, max(0.02, rng.gauss(0.16, 0.07))))
    furo_hands = min(kyokus, round(furo * 0.78))
    agari_points = round(agari * max(2000, rng.gauss(6800, 2200)))
    houjuu_points = -round(houjuu * max(1500, rng.gauss(5200, 1600)))

    # 细分计数按集合关系推，不能各造各的：否则「立直后和牌 40%」可能大于「和了率」，
    # 或「里宝率」分母与立直和了局数对不上。下面每条都保证子集不超过全集。
    reach_agari = min(agari, reach, _pick(rng, reach, 0.50))
    reach_houjuu = min(houjuu, reach - reach_agari, _pick(rng, reach - reach_agari, 0.25))
    reach_ryukyoku = max(0, min(reach - reach_agari - reach_houjuu, _pick(rng, reach - reach_agari - reach_houjuu, 0.26)))
    reach_first = round(reach * rng.uniform(0.72, 0.88))
    # 和牌 / 放铳那一刻的状态与上面两个集合是同一批局，必须相等
    agari_reach = reach_agari
    houjuu_reach = reach_houjuu

    furo_agari = min(furo_hands, agari - agari_reach, _pick(rng, min(furo_hands, agari), 0.36))
    furo_houjuu = max(
        0, min(furo_hands - furo_agari, houjuu - houjuu_reach, _pick(rng, min(furo_hands, houjuu), 0.16))
    )
    furo_ryukyoku = max(
        0, min(furo_hands - furo_agari - furo_houjuu, _pick(rng, furo_hands, 0.14))
    )
    agari_furo = furo_agari
    houjuu_furo = furo_houjuu

    houjuu_to_reach = round(houjuu * rng.uniform(0.45, 0.65))
    houjuu_to_furo = max(0, min(houjuu - houjuu_to_reach, round(houjuu * rng.uniform(0.20, 0.35))))

    bombed = rng.choices([0, 1, 2], weights=[0.88, 0.10, 0.02])[0]

    return {
        "kyokus": kyokus,
        "agari": agari,
        "tsumo": tsumo,
        "houjuu": houjuu,
        "ryukyoku": ryukyoku,
        "reach": reach,
        "furo": furo,
        "furo_hands": furo_hands,
        "agari_points": agari_points,
        "houjuu_points": houjuu_points,
        "final_score": score,
        "final_rank": rank,
        "seat": rng.randint(0, 3),
        "reach_agari": reach_agari,
        "reach_houjuu": reach_houjuu,
        "reach_declare_houjuu": 0,
        "reach_ryukyoku": reach_ryukyoku,
        "reach_first": reach_first,
        "reach_chase": reach - reach_first,
        "reach_chased": round(reach * rng.uniform(0.05, 0.15)),
        # 立直和牌含供托，收得比平场高；放铳支出含交出的立直棒
        "reach_income": reach_agari * rng.randint(5200, 8200),
        "reach_expense": reach_houjuu * rng.randint(4200, 7800),
        "reach_junme_sum": reach * rng.randint(7, 11),
        "agari_junme_sum": agari * rng.randint(9, 12),
        "agari_reach": agari_reach,
        "agari_furo": agari_furo,
        "houjuu_hands": houjuu,
        "houjuu_reach": houjuu_reach,
        "houjuu_furo": houjuu_furo,
        "houjuu_to_reach": houjuu_to_reach,
        "houjuu_to_furo": houjuu_to_furo,
        "furo_agari": furo_agari,
        "furo_houjuu": furo_houjuu,
        "furo_ryukyoku": furo_ryukyoku,
        "bombed": bombed,
        "bombed_pts": bombed * rng.randint(8000, 16000),
        "ura_win": reach_agari,
        "ura_hit": _pick(rng, reach_agari, 0.30),
        "max_honba": rng.choices([0, 1, 2, 3], weights=[0.50, 0.30, 0.15, 0.05])[0],
        "oya_kyokus": (ok := max(1, round(kyokus * rng.uniform(0.22, 0.32)))),
        "oya_agari": (oa := min(agari, _pick(rng, ok, 0.27))),
        "oya_houjuu": (oh := min(houjuu, _pick(rng, ok, 0.13))),
        "oya_win_pts": oa * rng.randint(7500, 11500),
        "oya_deal_pts": oh * rng.randint(4500, 6800),
    }


def _fake_decisions(rng: random.Random, uuid: str) -> list[dict]:
    """造 3 条形态合理的偏离决策，仅用于跑通复盘视图。"""
    sample_melds = ["pon:*P,P,P", "chi:*6m,5mr,7m", "pon:*E,E,E", "chi:*3p,2p,4p"]
    out = []
    for _ in range(3):
        junme = rng.randint(1, 18)
        has_meld = junme >= 6 and rng.random() < 0.35
        hand = rng.sample(TILES, 10 if has_meld else 13)
        exp_tile, act_tile, alt_tile = rng.sample(hand, 3)
        actual = f"打 {act_tile}"
        expected = f"打 {exp_tile}"
        conf = round(rng.uniform(0.72, 0.96), 4)
        ql = round(rng.uniform(0.04, 0.42), 4)
        shanten = rng.randint(0, 4)
        p1 = round(conf * 100.0, 1)
        rem = max(0.4, round(100.0 - p1, 1))
        p2 = round(rem * 0.65, 1)
        p3 = round(max(0.1, rem - p2), 1)
        dq2 = round(-ql * 0.45, 3)
        cands = f"{expected}|{p1:.1f}|0.000;打 {alt_tile}|{p2:.1f}|{dq2:.3f};{actual}|{p3:.1f}|{-ql:.3f}"
        out.append(
            {
                "uuid": uuid,
                "kyoku": rng.randint(0, 11),
                "honba": rng.randint(0, 2),
                "junme": junme,
                "tehai": " ".join(hand),
                "actual": actual,
                "expected": expected,
                "confidence": conf,
                "q_loss": ql,
                "kind": (k := rng.choices(["heqie", "furo", "riichi", "defense"], weights=[0.55, 0.18, 0.12, 0.15])[0]),
                "shanten": shanten,
                "dora": rng.choice(TILES),
                "jikaze": rng.choice(["E", "S", "W", "N"]),
                "kyoku_rank": rng.randint(1, 4),
                "kyoku_score": rng.randrange(12000, 38000, 100),
                "opp_riichi": rng.choice([1, 2]) if k == "defense" else rng.choices([0, 1], weights=[0.85, 0.15])[0],
                "fuuros": rng.choice(sample_melds) if has_meld else "",
                "tiles_left": max(2, 70 - junme * 4 + rng.randint(-2, 2)),
                "furiten": 1 if (shanten == 0 and rng.random() < 0.12) else 0,
                "candidates": cands,
            }
        )
    return out


def _fake_junme(rng: random.Random, uuid: str) -> list[dict]:
    """巡目统计：合成数据的分母不需要对齐真实报告，但必须合法、覆盖每局。"""
    out = []
    for j in range(2, 19):
        decisions = rng.randint(6, 18)
        out.append({
            "uuid": uuid,
            "junme": j,
            "decisions": decisions,
            "deviations": rng.randint(0, decisions // 3),
        })
    return out


def generate(count: int = 240, seed: int = 20251128) -> tuple[list[dict], list[dict], list[dict], list[dict], list[dict]]:
    rng = random.Random(seed)
    start = datetime(2025, 3, 1)
    day = start
    paipu: list[dict] = []
    results: list[dict] = []
    stats: list[dict] = []
    decisions: list[dict] = []
    junme: list[dict] = []
    prev_at: datetime | None = None

    for i in range(count):
        # 对局不是均匀分布的：多数在晚间，且存在几天不打的空档
        day += timedelta(days=rng.choice([0, 0, 1, 1, 1, 2, 3, 5]))
        at = day.replace(hour=rng.randint(19, 23), minute=rng.randint(0, 59), second=0)
        # 同一天两局可能被抽成「先 23 点、后 19 点」，时间轴就倒挂了。
        # 段位是按时间顺序推进的，倒挂会让切段时凭空出现一次掉段。
        if prev_at is not None and at <= prev_at:
            at = prev_at + timedelta(minutes=rng.randint(8, 40))
        prev_at = at
        rank = rng.choices([1, 2, 3, 4], weights=RANK_WEIGHTS)[0]
        low, high = SCORE_RANGES[rank]
        score = 25000 + rng.randint(low, high)

        uuid = _fake_uuid(rng, at, i)
        dan = DAN_LADDER[min(len(DAN_LADDER) - 1, i * len(DAN_LADDER) // max(1, count))]
        # 房间跟段位绑定（雀杰在金之间、雀豪/雀圣在玉之间），与真实数据的段位轨迹一致。
        # 若随机选房间，同一段位会在金/玉间反复跳，段位分走势被切成几十个碎片段。
        room = "Gold" if dan.startswith("Ex") else "Jade"
        own_rank = DAN_BASE[dan[:2]] + int(dan[2]) - 1
        opp_dan = round(max(1.0, own_rank + rng.gauss(-0.6, 1.1)), 2)
        url = f"https://mahjongsoul.game.yo-star.com/?paipu={uuid}_a00000000"
        row = {
            "uuid": uuid,
            "paipu_url": url,
            "start_time": at.strftime("%Y-%m-%d %H:%M:%S"),
            "score": score,
            "rank": rank,
            "room": room,
            "dan": dan,
            "opp_dan": opp_dan,
        }
        paipu.append(row)

        # 评分缓慢上行、波动稳定；顺位与评分相互独立（真实数据里也是这样）
        rating = 76 + i * 0.03 + rng.gauss(0, 5.5)
        rating = max(55.0, min(98.0, rating))
        match_rate = rating * 0.86 + rng.gauss(0, 3.5)
        match_rate = max(45.0, min(99.0, match_rate))
        total = rng.randint(70, 110)
        matches = round(total * match_rate / 100)

        results.append(
            {
                # 结果文件与 review.py 的列保持一致，不把段位混进去
                **{k: v for k, v in row.items() if k in FIELDS_RESULT},
                "rating": round(rating, 2),
                "match_rate": round(match_rate, 2),
                "matches": matches,
                "total": total,
                "report_url": "",
            }
        )
        stats.append({"uuid": uuid, **_fake_stats(rng, rank, score)})
        decisions.extend(_fake_decisions(rng, uuid))
        junme.extend(_fake_junme(rng, uuid))

    paipu.sort(key=lambda r: r["start_time"], reverse=True)
    results.sort(key=lambda r: r["start_time"], reverse=True)
    stats.sort(key=lambda r: r["uuid"])
    decisions.sort(key=lambda r: (r["uuid"], -r["confidence"]))
    junme.sort(key=lambda r: (r["uuid"], r["junme"]))
    return paipu, results, stats, decisions, junme


def _fake_skills(rng: random.Random, uuid: str) -> list[dict]:
    specs = [("heqie", 45, 75, 0.78), ("furo", 8, 22, 0.72), ("riichi", 3, 9, 0.80), ("defense", 6, 18, 0.70)]
    out = []
    for kind, lo, hi, acc in specs:
        d = rng.randint(lo, hi)
        m = min(d, max(0, round(d * (acc + rng.gauss(0, 0.08)))))
        mis = d - m
        ql = round(mis * rng.uniform(0.05, 0.16), 4)
        bl = _pick(rng, mis, 0.25)
        ov = _pick(rng, mis, 0.32) if kind in ("furo", "riichi") else 0
        un = _pick(rng, max(0, mis - ov), 0.85) if kind in ("furo", "riichi") else 0
        out.append({
            "uuid": uuid,
            "kind": kind,
            "decisions": d,
            "matches": m,
            "q_loss_sum": ql,
            "blunders": bl,
            "over_act": ov,
            "under_act": un,
        })
    return out


def write(data_dir: Path, count: int = 240, seed: int = 20251128) -> Path:
    paipu, results, stats, decisions, junme = generate(count, seed)
    rng = random.Random(seed + 1)
    skills = [row for g in paipu for row in _fake_skills(rng, g["uuid"])]
    data_dir.mkdir(parents=True, exist_ok=True)

    with (data_dir / "paipu_list.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS_PAIPU)
        writer.writeheader()
        writer.writerows(paipu)

    with (data_dir / "mortal_results.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS_RESULT)
        writer.writeheader()
        writer.writerows(results)

    with (data_dir / "mortal_stats.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS_STATS)
        writer.writeheader()
        writer.writerows(stats)

    with (data_dir / "mortal_decisions.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS_DECISIONS)
        writer.writeheader()
        writer.writerows(decisions)

    with (data_dir / "mortal_junme.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS_JUNME)
        writer.writeheader()
        writer.writerows(junme)

    with (data_dir / "mortal_skills.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS_SKILLS)
        writer.writeheader()
        writer.writerows(skills)

    span = f"{paipu[-1]['start_time'][:10]} → {paipu[0]['start_time'][:10]}"
    print(f"已生成 {len(paipu)} 局合成数据 → {data_dir}（{span}）", flush=True)
    return data_dir


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m majoul sample", description="生成合成数据集")
    ap.add_argument("--out", type=Path, default=DATA_ROOT / "sample")
    ap.add_argument("--games", type=int, default=240)
    ap.add_argument("--seed", type=int, default=20251128)
    args = ap.parse_args(argv)
    write(args.out, args.games, args.seed)
    return 0
