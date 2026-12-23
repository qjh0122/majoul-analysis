"""从 mjai 报告 JSON 取回每局的牌效率统计（和了率、放铳率等）。

为什么这一步值得单独做：``review`` 提交完一局后，结果页的 ``?data=`` 指向一份
**静态** 报告 JSON（``/report/<hash>.json``）。取它既不需要过 hCaptcha，也不消耗
代解额度，所以 500 局全量回填只要几分钟，且可以随时重跑。

由此带来的口径问题，写在这里免得以后误判：

* ``review.kyokus[].relative_scores`` 不是累计分数，拿它当积分链会算出错误顺位
  （实测 24 局只有 7 局吻合）。真正的分数要在 ``mjai_log`` 上按事件累加，
  且必须处理 ``reach_accepted`` 的 −1000 立直棒，否则总和不是 100000。
* 和了点 / 铳点直接取 ``deltas``，因此 **含本场费与立直棒**，不是纯打点。
  报表里按这个口径标注，不另做还原。
* 座位由报告的 ``player_id`` 给出，它指向被评分的那一家；本项目只分析本人，
  所以这个值就是要用的座位。
"""

from __future__ import annotations

import argparse
import csv
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse

import requests

from . import fetchcache

ORIGIN = "https://mjai.ekyu.moe"

# requests.Session 不是线程安全的（官方文档明说）。按线程各持一个：既能复用连接，
# 又不会两个线程同时往同一个连接池里塞请求。
_local = threading.local()


def _session() -> requests.Session:
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
    return _local.session

BASE_FIELDS = [
    "uuid",
    "kyokus",
    "agari",
    "tsumo",
    "houjuu",
    "ryukyoku",
    "reach",
    "furo",
    "furo_hands",
    "agari_points",
    "houjuu_points",
    "final_score",
    "final_rank",
]

# A 档细分指标：全部从 mjai_log 的事件链按小局提取，不新增数据源、不花钱。
# 每一项都是「分子计数」，比率由 dataset/前端按相应分母算——CSV 里存分子而不是
# 预先除好的百分比，是为了让口径（分母是局还是次数）只有一个地方说了算。
DETAIL_FIELDS = [
    "seat",                 # 本人座位 0-3；坐席顺位按它分组
    "reach_agari",          # 立直和牌局数
    "reach_houjuu",         # 立直成立后放铳局数（非瞬间放铳）
    "reach_declare_houjuu", # 立直宣言牌瞬间放铳局数（reach 后未 reach_accepted 即被 ron）
    "reach_ryukyoku",       # 立直流局局数
    "reach_first",          # 先制立直局数（立直时场上无人立直）
    "reach_chase",          # 追立局数（本人立直时已有人立直）
    "reach_chased",         # 被追立局数（本人立直后别人立直）
    "reach_income",         # 立直和牌收入合计（含供托）
    "reach_expense",        # 立直放铳支出合计（含立直棒，取绝对值）
    "reach_junme_sum",      # 立直巡目合计（全场摸牌次数）
    "agari_junme_sum",      # 和牌巡目合计
    "agari_reach",          # 和牌时本人立直的局数
    "agari_furo",           # 和牌时本人副露的局数
    "houjuu_hands",         # 放铳的小局数（一炮双响计 1 局；houjuu 保留事件次数供平均铳点用）
    "houjuu_reach",         # 放铳时本人立直的局数
    "houjuu_furo",          # 放铳时本人副露的局数
    "houjuu_to_reach",      # 放铳至立直家的局数
    "houjuu_to_furo",       # 放铳至副露家的局数
    "furo_agari",           # 本人副露局中最终和牌的局数
    "furo_houjuu",          # 本人副露局中最终放铳的局数
    "furo_ryukyoku",        # 本人副露局中最终流局的局数
    "bombed",               # 被炸次数（被自摸且失点 ≥8000）
    "bombed_pts",           # 被炸失点合计
    "ura_win",              # 能判定里宝的立直和了局数（与 reach_agari 交叉验证）
    "ura_hit",              # 其中里宝牌命中手的局数
    "max_honba",            # 本场数最大值（连庄强度）
    "oya_kyokus",           # 亲家（庄家）小局数
    "oya_agari",            # 亲家和了次数
    "oya_houjuu",           # 亲家放铳小局数
    "oya_win_pts",          # 亲家和了点数合计
    "oya_deal_pts",         # 亲家放铳失点合计
]

# 可选增强列：mjai 静态 JSON 约 15 天后会过期 404，绝不能因新增可选列而删除已有历史行
_OPTIONAL_FIELDS = {
    "oya_kyokus", "oya_agari", "oya_houjuu", "oya_win_pts", "oya_deal_pts",
}

FIELDS = BASE_FIELDS + DETAIL_FIELDS


def snake_to_camel(name: str) -> str:
    """reports 的蛇形列名 → 前端字段名（dataset 统一用它，避免两处手写映射）。"""
    first, *rest = name.split("_")
    return first + "".join(x.title() for x in rest)


# 宝牌指示牌 → 宝牌。数牌 9→1；风牌 东南西北循环；三元牌 白发中循环。
# mjai 的牌表示：E/S/W/N 为风，P/F/C 为白/发/中，'5pr' 这类是赤五。
_NEXT_TILE = {"E": "S", "S": "W", "W": "N", "N": "E", "P": "F", "F": "C", "C": "P"}


def dora_from_marker(marker: str) -> str:
    if marker in _NEXT_TILE:
        return _NEXT_TILE[marker]
    return f"{int(marker[0]) % 9 + 1}{marker[1]}"


def base_tile(tile: str) -> str:
    """赤五按普通五计：里宝判定只看点数，不分赤。"""
    return tile[:2] if tile.endswith("r") else tile


def derive_ura(doc: dict) -> dict:
    """里宝率：立直和了时，里宝指示牌对应的宝牌出现在和牌牌型里的局数。

    数据来源是两个字段的组合，缺一不可：
    * ``review.kyokus[].end_status`` 给 ``ura_markers``（立直和牌才翻里宝）；
    * ``review.kyokus[].entries[-1].state.tehai`` 给和牌那一刻的手牌。
      自摸是 14 张，荣和是 13 张——荣和的和牌张要另外补，否则漏算一张。

    立直状态不能看 ``entries[].at_self_riichi``：实测在本人立直和牌的局里它
    **恒为 False**，拿它判会得到 0。改从 ``mjai_log`` 的 ``reach_accepted`` 判。

    ``review.kyokus`` 与 ``mjai_log`` 的局顺序一一对应（实测 25 局零错位），
    按索引对齐取每局的立直与放铳牌。
    """
    seat = doc.get("player_id")
    out = {"ura_win": 0, "ura_hit": 0}
    if seat not in (0, 1, 2, 3):
        return out

    # 按局收集：本人是否立直、该局最后一张打牌（荣和时即放铳牌）
    meta: list[dict] = []
    cur: dict | None = None
    for event in doc.get("mjai_log") or []:
        kind = event.get("type")
        if kind == "start_kyoku":
            cur = {"reach": False, "last_dahai": None}
        elif cur is None:
            continue
        elif kind == "reach_accepted" and event.get("actor") == seat:
            cur["reach"] = True
        elif kind == "dahai":
            cur["last_dahai"] = (event.get("actor"), event.get("pai"))
        elif kind == "end_kyoku":
            meta.append(cur)
            cur = None

    for i, kyoku in enumerate((doc.get("review") or {}).get("kyokus") or []):
        if i >= len(meta) or not meta[i]["reach"]:
            continue
        # 一炮多响时 end_status 有多条 hora，必须找 actor == seat 的那条；
        # 取 [0] 会拿到别人的和牌（实测 3 局因此漏算）。
        ends = kyoku.get("end_status") or []
        end = next(
            (x for x in ends if x.get("type") == "hora" and x.get("actor") == seat),
            None,
        )
        if end is None:
            continue
        markers = end.get("ura_markers") or []
        entries = kyoku.get("entries") or []
        if not markers or not entries:
            continue

        hand = list(entries[-1].get("state", {}).get("tehai") or [])
        if end.get("target") != seat:
            # 荣和：和牌牌型还包含别人打出的那张
            actor, pai = meta[i]["last_dahai"] or (None, None)
            if pai and actor != seat:
                hand.append(pai)
        if not hand:
            continue

        doras = {dora_from_marker(m) for m in markers}
        out["ura_win"] += 1
        if any(base_tile(t) in doras for t in hand):
            out["ura_hit"] += 1
    return out


def derive_detail(doc: dict) -> dict:
    """按小局提取 A 档细分指标。

    ``mjai_log`` 没有 yaku / 一发 / 听牌字段，所以这里只取事件链确实能证明的部分。
    状态机按 ``start_kyoku`` 切小局，避免把上一局的立直/副露状态带到下一局。

    几个容易算错的口径：
    * 立直以 ``reach_accepted`` 为准（``reach`` 只是宣言，可能被截断）；
    * 自摸的判据是 ``actor == target``，不是 target 为空；
    * 先制/追立看的是本人 ``reach_accepted`` 那一刻场上有没有别人立直——
      注意要在把本人记进立直集合**之前**判断，否则永远算成追立；
    * 巡目数用 ``tsumo`` 事件数（全场摸牌次数），和牌/立直发生在第几次摸牌。
    """
    seat = doc.get("player_id")
    out = {k: 0 for k in DETAIL_FIELDS}
    if seat not in (0, 1, 2, 3):
        return out
    out["seat"] = seat

    # 当前小局的状态；每次 start_kyoku 重置
    st: dict = {}

    def new_kyoku(honba: int, is_oya: bool) -> dict:
        return {
            "honba": honba,
            "is_oya": is_oya,
            "reach_by": set(),       # 已立直成立的座位
            "self_reach": False,
            "self_reach_declared": False,  # 本人已宣告立直但尚未 reach_accepted
            "self_chased": False,    # 本小局是否已被追立（多家追立只计 1 局）
            "self_houjuu": False,    # 本小局是否已放铳（一炮双响局级指标只计 1 局）
            # 本小局放铳对手最高状态等级（优先级：3 立直 > 2 副露 > 1 默听，0 未放铳）
            "houjuu_kind": 0,
            "ended": False,          # 防止异常日志重复 end_kyoku 重复结算
            "self_furo": False,
            "furo_by": set(),        # 已副露的座位
            "self_reach_junme": 0,
        }

    def flush_kyoku() -> None:
        if not st or st["ended"]:
            return
        st["ended"] = True
        if st["is_oya"]:
            out["oya_kyokus"] += 1
        # 立直巡目与放铳局数/对象分类均在局末只结算一次。
        if st["self_reach"]:
            out["reach_junme_sum"] += st["self_reach_junme"]
        if st["houjuu_kind"] > 0:
            out["houjuu_hands"] += 1
            if st["is_oya"]:
                out["oya_houjuu"] += 1
            if st["houjuu_kind"] == 3:
                out["houjuu_to_reach"] += 1
            elif st["houjuu_kind"] == 2:
                out["houjuu_to_furo"] += 1

    for event in doc.get("mjai_log") or []:
        kind = event.get("type")
        if kind == "start_kyoku":
            flush_kyoku()
            honba = int(event.get("honba") or 0)
            st = new_kyoku(honba, event.get("oya") == seat)
            out["max_honba"] = max(out["max_honba"], honba)
            continue
        if not st:
            continue

        actor = event.get("actor")
        target = event.get("target")
        deltas = event.get("deltas") or []

        if kind == "tsumo":
            # 只数本人的摸牌次数：四家都数会得到 4 倍（实测平均 43 巡，荒谬）。
            # 本人 tsumo 次数与 review.entries[].junme 一致（实测第一小局均为 12）。
            if actor == seat:
                st["tsumo"] = st.get("tsumo", 0) + 1
        elif kind == "reach":
            if actor == seat:
                st["self_reach_declared"] = True
        elif kind == "reach_accepted":
            if actor in (0, 1, 2, 3):
                # 先制/追立必须在把本人加入集合之前判断
                if actor == seat:
                    st["self_reach"] = True
                    st["self_reach_declared"] = False
                    st["self_reach_junme"] = st.get("tsumo", 0)
                    if st["reach_by"]:
                        out["reach_chase"] += 1
                    else:
                        out["reach_first"] += 1
                elif st["self_reach"] and not st["self_chased"]:
                    st["self_chased"] = True
                    out["reach_chased"] += 1
                st["reach_by"].add(actor)
        elif kind in ("chi", "pon", "daiminkan", "kakan"):
            # 暗杠 ankan 不在其中：门清手牌仍是门清，牌谱屋也归在杠而非副露
            if actor == seat:
                st["self_furo"] = True
            if actor in (0, 1, 2, 3):
                st["furo_by"].add(actor)
        elif kind == "hora":
            mine = deltas[seat] if len(deltas) == 4 else 0
            if actor == seat:
                out["agari_junme_sum"] += st.get("tsumo", 0)
                if st["is_oya"]:
                    out["oya_agari"] += 1
                    out["oya_win_pts"] += max(0, mine)
                if st["self_reach"]:
                    out["reach_agari"] += 1
                    out["reach_income"] += mine
                    out["agari_reach"] += 1
                elif st["self_furo"]:
                    out["agari_furo"] += 1
                if st["self_furo"]:
                    out["furo_agari"] += 1
            elif target == seat:
                if st["is_oya"]:
                    out["oya_deal_pts"] += abs(mine)
                if st["self_reach"]:
                    out["reach_expense"] += abs(mine)
                if not st["self_houjuu"]:
                    st["self_houjuu"] = True
                    if st["self_reach"]:
                        out["reach_houjuu"] += 1
                        out["houjuu_reach"] += 1
                    elif st["self_reach_declared"]:
                        out["reach_declare_houjuu"] += 1
                    elif st["self_furo"]:
                        out["houjuu_furo"] += 1
                    if st["self_furo"]:
                        out["furo_houjuu"] += 1
                # 放铳至：先在 hora 记最高优先级（立直 3 > 副露 2 > 默听 1），在 end_kyoku 统一结算一次，
                # 保证一炮双响时 houjuu_to_reach + houjuu_to_furo <= houjuu_hands 且不受事件顺序影响。
                rank_kind = 3 if actor in st["reach_by"] else (2 if actor in st["furo_by"] else 1)
                if rank_kind > st["houjuu_kind"]:
                    st["houjuu_kind"] = rank_kind
            elif actor == target and mine <= -8000:
                # 别人自摸、本人失点达到满贯，牌谱屋口径的「被炸」
                out["bombed"] += 1
                out["bombed_pts"] += abs(mine)
        elif kind == "ryukyoku":
            if st["self_reach"]:
                out["reach_ryukyoku"] += 1
            if st["self_furo"]:
                out["furo_ryukyoku"] += 1
        elif kind == "end_kyoku":
            flush_kyoku()

    flush_kyoku()
    return out


def report_json_url(report_url: str | None) -> str | None:
    """把 ``.../killerducky/?data=/report/x.json`` 换成静态 JSON 地址。"""
    if not report_url:
        return None
    target = (parse_qs(urlparse(report_url).query).get("data") or [""])[0]
    if not target:
        return None
    return target if target.startswith("http") else urljoin(ORIGIN, target)


def derive(doc: dict) -> dict | None:
    """从一份报告 JSON 里数出本人这一局的牌效率指标。"""
    seat = doc.get("player_id")
    log = doc.get("mjai_log") or []
    if seat not in (0, 1, 2, 3) or not log:
        return None

    kyokus = agari = tsumo = houjuu = ryukyoku = reach = furo = 0
    # 副露率按「有鸣牌的局数 / 总局数」算，不是鸣牌次数 / 局数：
    # 一局可以鸣两三次，用次数当分子会出现超过 100% 的「率」。
    called_hands: set[int] = set()
    agari_points = houjuu_points = 0
    scores = [25000, 25000, 25000, 25000]

    for event in log:
        kind = event.get("type")
        deltas = event.get("deltas") or []
        if kind == "start_kyoku":
            kyokus += 1
        elif kind == "reach_accepted":
            # 立直棒先离手，结算时并入和了者的 deltas；不先扣掉的话总分对不上
            if event.get("actor") == seat:
                reach += 1
            if event.get("actor") in (0, 1, 2, 3):
                scores[event["actor"]] -= 1000
        elif kind == "hora":
            if event.get("actor") == seat:
                agari += 1
                if event.get("target") == seat:
                    tsumo += 1
                agari_points += deltas[seat] if len(deltas) == 4 else 0
            elif event.get("target") == seat:
                houjuu += 1
                houjuu_points += deltas[seat] if len(deltas) == 4 else 0
        elif kind == "ryukyoku":
            ryukyoku += 1
        elif kind in ("chi", "pon", "daiminkan", "kakan"):
            # 副露只算开门的鸣牌。暗杠（ankan）手牌仍是门清，不计入——
            # 牌谱屋口径里它归在杠而不是副露，混进来会把门清打法误判成副露打法。
            if event.get("actor") == seat:
                furo += 1
                called_hands.add(kyokus)

        if kind in ("hora", "ryukyoku") and len(deltas) == 4:
            for i, delta in enumerate(deltas):
                scores[i] += delta

    if not kyokus:
        return None

    order = sorted(range(4), key=lambda i: -scores[i])
    result = {
        "kyokus": kyokus,
        "agari": agari,
        "tsumo": tsumo,
        "houjuu": houjuu,
        "ryukyoku": ryukyoku,
        "reach": reach,
        "furo": furo,
        "furo_hands": len(called_hands),
        "agari_points": agari_points,
        "houjuu_points": houjuu_points,
        "final_score": scores[seat],
        "final_rank": order.index(seat) + 1,
    }
    result.update(derive_detail(doc))
    result.update(derive_ura(doc))
    return result


def fetch(session: requests.Session, url: str) -> dict | None:
    """取一局的牌效率指标。原始 JSON 走进程内缓存，和 decisions 共用。"""
    doc = fetchcache.download(session, url)
    return derive(doc) if doc else None


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return [row for row in csv.DictReader(handle) if row.get("uuid")]


def upgrade_header(path: Path) -> bool:
    """若已有 CSV 缺少可选增强列，原子重写表头并保留全部历史行。"""
    if not path.exists() or path.stat().st_size == 0:
        return False
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        header = list(reader.fieldnames or [])
        if set(FIELDS).issubset(set(header)):
            return False
        rows = list(reader)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp, path)
    return True


def done_uuids(path: Path) -> set[str]:
    rows = read_csv(path)
    required = set(FIELDS) - _OPTIONAL_FIELDS
    # 仅在缺少核心列时重取；缺可选增强列（如庄/闲拆分）保留历史行不误删 404 过期局。
    if rows and any(required - set(row) for row in rows):
        return set()
    return {row["uuid"] for row in rows}


def append_rows(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    upgrade_header(path)
    new_file = not path.exists() or path.stat().st_size == 0
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction="ignore")
        if new_file:
            writer.writeheader()
        writer.writerows(rows)


def _write_merged(path: Path, existing: list[dict], fresh: list[dict]) -> None:
    """按 uuid 合并写回：新取回的 uuid 覆盖旧行，404 过期未取回的旧行完整保留。"""
    if not fresh:
        return
    fresh_ids = {r["uuid"] for r in fresh if r.get("uuid")}
    merged = [r for r in existing if r.get("uuid") not in fresh_ids] + fresh
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(merged)
    os.replace(tmp, path)


def run(data_dir: Path, *, workers: int = 4, limit: int = 0, verify: bool = True, refresh: bool = False) -> int:
    results = read_csv(data_dir / "mortal_results.csv")
    if not results:
        raise SystemExit(f"找不到 {data_dir / 'mortal_results.csv'}，先跑 review")

    out = data_dir / "mortal_stats.csv"
    existing = read_csv(out)
    done = done_uuids(out)
    merging = False
    if existing and (not done or refresh):
        # 不再预删旧表：mjai 静态 JSON 约 15 天后会过期 404，仅覆盖本次成功重取的 uuid，保留过期历史行
        merging = True
        done = set()
        print("安全重取模式：仅覆盖成功取回的对局，404 过期历史行将保留", flush=True)
    todo = [r for r in results if r["uuid"] not in done and report_json_url(r.get("report_url"))]
    if limit:
        todo = todo[:limit]

    print(f"总评分 {len(results)}  已取过 {len(done)}  本次待取 {len(todo)}", flush=True)
    if not todo:
        return 0

    paipu = {row["uuid"]: row for row in read_csv(data_dir / "paipu_list.csv")}

    def work(row: dict) -> dict | None:
        url = report_json_url(row.get("report_url"))
        stats = fetch(_session(), url) if url else None
        return {**stats, "uuid": row["uuid"]} if stats else None

    started = time.time()
    fetched: list[dict] = []
    all_fetched: list[dict] = []
    ok = mismatch = checked = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for n, row in enumerate(pool.map(work, todo), 1):
            if not row:
                print(f"  [{n}/{len(todo)}] 取回失败", flush=True)
                continue
            fetched.append(row)
            all_fetched.append(row)
            ok += 1

            # 顺手核对座位与结构：顺位必须完全一致（不一致说明 player_id 认错了人），
            # 分数允许 2000 以内误差：牌谱屋展示的是雀魂官方结算点数（含终局流局时
            # 归一位的立直供托），mjai_log 事件链不含这一步。只用来校验座次，不比点数。
            base = paipu.get(row["uuid"])
            if verify and base and base.get("score"):
                checked += 1
                diff = int(row["final_score"]) - int(base["score"])
                if int(row["final_rank"]) != int(base["rank"]) or abs(diff) > 2000:
                    mismatch += 1
                    print(
                        f"  ⚠ {row['uuid']} 重建 {row['final_score']}/{row['final_rank']}位 "
                        f"≠ 记录 {base['score']}/{base['rank']}位（差 {diff:+d}）",
                        flush=True,
                    )

            if not merging and n % 50 == 0:
                append_rows(out, fetched)
                fetched = []
                rate = n / max(1e-9, time.time() - started) * 60
                print(f"  [{n}/{len(todo)}] {rate:.0f} 局/分", flush=True)

    if merging:
        _write_merged(out, existing, all_fetched)
    else:
        append_rows(out, fetched)
    elapsed = (time.time() - started) / 60
    total = len(done_uuids(out))
    print(f"\n完成：成功 {ok}/{len(todo)} 局，累计 {total} 局，用时 {elapsed:.1f} 分 → {out}", flush=True)
    if checked:
        print(f"核对：{checked} 局里 {mismatch} 局与牌谱屋记录不一致", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    from .config import Settings

    ap = argparse.ArgumentParser(
        prog="python -m majoul reports",
        description="从报告 JSON 回填牌效率统计（不消耗代解额度）",
    )
    ap.add_argument("--data-dir", type=Path, default=None)
    ap.add_argument("--workers", type=int, default=4, help="并发请求数")
    ap.add_argument("--limit", type=int, default=0, help="最多取多少局，0 为全部")
    ap.add_argument("--no-verify", action="store_true", help="不与牌谱屋记录核对")
    ap.add_argument("--refresh", action="store_true", help="口径变更后强制全量重取（表头不变时靠它触发）")
    args = ap.parse_args(argv)

    settings = Settings.load(data_dir=args.data_dir)
    return run(
        settings.data_dir, workers=max(1, args.workers), limit=args.limit,
        verify=not args.no_verify, refresh=args.refresh,
    )
