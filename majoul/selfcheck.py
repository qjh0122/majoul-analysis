"""自查统计：一趟时间序列里，成绩是自然进步还是外挂接入。

方法来自对「查挂」这件事的拆解：AI 代打不是单纯变强，而是**方差塌缩**——
人打牌会有状态起伏，每局决策质量波动很大；一旦换成同一个模型做决策，
分数反而变得极其稳定。因此判定的核心不是「有没有变强」，而是
「变强的同时波动有没有变小」。

流程：
    1. 全程判定：如果整体一致率、rating、高分局占比三项都超过阈值，
       说明整段数据都由 AI 产出，直接给出高置信结论。
    2. 变点检测：在一致率序列上找使 Welch t 检验 p 值最小的切分点。
    3. 四维检验：rating 均值、一致率均值、一致率方差、高分局占比。
    4. 门控：方差未显著下降时，无论其余维度多显著，一律判「自然进步」。
       Fisher 合并只在门控通过后用作分级，不参与“是不是”的判断。

这套逻辑只能筛查，不能定罪；本项目只在本人数据上运行。
"""

from __future__ import annotations

from datetime import datetime

import numpy as np
from scipy import stats

from .util import clean, num

# 变点两侧至少要留多少局，避免把切分点贴到序列两端造成伪显著
DEFAULT_MIN_WINDOW = 8
# 判定用的最小分段。找变点只需要 8 局就能定位，但「波动是否下降」是方差估计，
# 9 局的尾段足以把 var_ratio 推到 5 以上，整条结论就挂在这 9 局上。
# 低于这个长度时不再接受变点，直接报数据不足。
MIN_VERDICT_SEGMENT = 30

# 高分局阈值（rating ≥ 90 视为该局决策质量很高）
HIGH_RATING = 90.0

# 全程判定阈值：三项同时达标才触发
FULLTIME_MR = 81.0
FULLTIME_RATING = 91.0
FULLTIME_HIGH_PCT = 70.0

# 方差门控：p 显著且前后方差比大于该倍数，才认为波动真的塌缩了
GATE_P = 0.05
GATE_VAR_RATIO = 1.3

# 门控未通过但一致率跳变超过该幅度时，不下“自然进步”的结论，改判“性质不明”
ALERT_DELTA_MR = 8.0

DIM_LABELS = {
    "dim1": "Rating 水平偏移",
    "dim2": "一致率水平偏移",
    "dim3": "一致率方差下降",
    "dim4": "高分局占比上升",
}


def _series(games: list[dict]) -> tuple[list[dict], np.ndarray, np.ndarray]:
    """过滤出可用对局（有时间、有评分），按时间升序返回。"""
    usable = [
        g
        for g in games
        if g.get("startTime") and g.get("rating") is not None and g.get("matchRate") is not None
    ]
    usable.sort(key=lambda g: g["startTime"])
    mr = np.array([float(g["matchRate"]) for g in usable], dtype=float)
    rating = np.array([float(g["rating"]) for g in usable], dtype=float)
    return usable, mr, rating


def _cohen_d(before: np.ndarray, after: np.ndarray) -> float:
    pooled = np.sqrt((np.var(before, ddof=1) + np.var(after, ddof=1)) / 2)
    return float((np.mean(after) - np.mean(before)) / pooled) if pooled > 0 else 0.0


def find_changepoint(series: np.ndarray, min_window: int = DEFAULT_MIN_WINDOW) -> dict:
    """在序列上找前后均值差异最显著的切分点（只考虑上升方向的变点）。"""
    n = len(series)
    best = {"idx": -1, "delta": 0.0, "p": 1.0, "t": 0.0, "cohenD": 0.0}
    if n < min_window * 2:
        return best

    for i in range(min_window, n - min_window + 1):
        before, after = series[:i], series[i:]
        delta = float(np.mean(after) - np.mean(before))
        if delta <= 0:
            continue
        t_stat, p = stats.ttest_ind(before, after, equal_var=False)
        if p < best["p"] or (abs(p - best["p"]) < 1e-4 and delta > best["delta"]):
            best = {
                "idx": i,
                "delta": delta,
                "p": float(p),
                "t": float(t_stat),
                "cohenD": _cohen_d(before, after),
            }
    return best


def _insufficient(**extra) -> dict:
    return {"p_value": 1.0, "insufficient": True, **extra}


def _mean_shift(before: np.ndarray, after: np.ndarray) -> dict:
    """Welch t 检验 + Mann-Whitney U，取较小 p 作为该维度的代表值。"""
    if len(before) < 2 or len(after) < 2:
        return _insufficient(
            mean_before=float(np.mean(before)) if len(before) else 0.0,
            mean_after=float(np.mean(after)) if len(after) else 0.0,
            delta=0.0, cohen_d=0.0,
        )
    t_stat, p_welch = stats.ttest_ind(before, after, equal_var=False)
    u_stat, p_mwu = stats.mannwhitneyu(before, after, alternative="two-sided")
    return {
        "p_value": float(min(p_welch, p_mwu)),
        "p_welch": float(p_welch),
        "p_mwu": float(p_mwu),
        "t_stat": float(t_stat),
        "u_stat": float(u_stat),
        "cohen_d": _cohen_d(before, after),
        "delta": float(np.mean(after) - np.mean(before)),
        "mean_before": float(np.mean(before)),
        "mean_after": float(np.mean(after)),
        "insufficient": False,
    }


def _variance_drop(before: np.ndarray, after: np.ndarray) -> dict:
    """F 检验：前段方差 / 后段方差。比值 > 1 表示波动变小。"""
    if len(before) < 2 or len(after) < 2:
        return _insufficient(
            F=0.0, var_before=0.0, var_after=0.0, std_before=0.0, std_after=0.0, var_ratio=1.0
        )
    var_before = float(np.var(before, ddof=1))
    var_after = float(np.var(after, ddof=1))
    if var_after == 0:
        if var_before == 0:
            f_stat, p_value, ratio = 1.0, 1.0, 1.0
        else:
            f_stat, p_value, ratio = float("inf"), 0.0, float("inf")
    else:
        f_stat = var_before / var_after
        p_value = float(stats.f.sf(f_stat, len(before) - 1, len(after) - 1))
        ratio = f_stat
    return {
        "p_value": p_value,
        "F": f_stat,
        "var_before": var_before,
        "var_after": var_after,
        "std_before": float(np.std(before, ddof=1)),
        "std_after": float(np.std(after, ddof=1)),
        "var_ratio": ratio,
        "insufficient": False,
    }


def _high_rate_rise(before: np.ndarray, after: np.ndarray, threshold: float = HIGH_RATING) -> dict:
    """二项检验：后段高分局占比是否高于前段基准。"""
    if len(before) < 2 or len(after) < 2:
        return _insufficient(k=0, m=0, p0=0.0, rate_after=0.0, threshold=threshold)
    high_before = int((before >= threshold).sum())
    p0 = max(high_before / len(before), 1.0 / len(before))
    k, m = int((after >= threshold).sum()), len(after)
    p_value = float(stats.binomtest(k, m, p0, alternative="greater").pvalue)
    return {
        "p_value": p_value,
        "k": k,
        "m": m,
        "p0": p0,
        "rate_after": k / m if m else 0.0,
        "n_high_before": high_before,
        "n_before": len(before),
        "threshold": threshold,
        "insufficient": False,
    }


def _fulltime(mr: np.ndarray, rating: np.ndarray) -> dict:
    """全程判定：三项同时达标才算整段数据都由 AI 产出。"""
    valid = rating[rating > 0]
    mean_mr = float(np.mean(mr)) if len(mr) else 0.0
    mean_rating = float(np.mean(valid)) if len(valid) else 0.0
    high_pct = float((valid >= HIGH_RATING).mean() * 100) if len(valid) else 0.0
    hit_mr = mean_mr >= FULLTIME_MR
    hit_rating = mean_rating >= FULLTIME_RATING
    hit_pct = high_pct >= FULLTIME_HIGH_PCT
    return {
        "is_fulltime": hit_mr and hit_rating and hit_pct,
        "mean_mr": mean_mr,
        "mean_rating": mean_rating,
        "high_pct": high_pct,
        "hit_mr": hit_mr,
        "hit_rating": hit_rating,
        "hit_pct": hit_pct,
    }


def _fisher(p_values: list[float]) -> tuple[float, float]:
    """Fisher 合并。返回 (χ², 合并后的 p)。

    这里返回 p 而不是「1 − p」：把 1 − p 当置信度会骗人。四个维度里只有一个
    显著、其余三个接近 1 时，合并 p 可能是 0.15（不显著），但 1 − p = 0.85
    看起来像「85% 置信」，分级阈值一套上去就判成「高度疑似」。
    """
    tiny = np.finfo(float).tiny
    valid = [max(p, tiny) for p in p_values if p < 1.0]
    if not valid:
        return 0.0, 1.0
    chi2 = -2.0 * sum(np.log(p) for p in valid)
    combined = float(stats.chi2.sf(chi2, 2 * len(valid)))
    return float(chi2), combined


def _bh(p_values: list[float]) -> list[float]:
    """Benjamini-Hochberg 校正，返回与输入同序的 q 值。

    Fisher 回答「整体有没有异常」，BH 回答「哪几个维度单独成立」。两者不叠加：
    对同一批数据惩罚两次，只会让结论更难下。
    """
    m = len(p_values)
    if not m:
        return []
    order = sorted(range(m), key=lambda i: p_values[i])
    q = [1.0] * m
    running = 1.0
    for rank in range(m, 0, -1):
        i = order[rank - 1]
        running = min(running, p_values[i] * m / rank)
        q[i] = min(running, 1.0)
    return q


def _verdict(
    combined_p: float,
    var_dim: dict | None,
    delta_mr: float,
    significant: int = 0,
    total: int = 4,
) -> tuple[str, str]:
    """门控在前：方差没有显著塌缩就不谈 AI。

    分级用合并 p 的标准阈值（0.05 / 0.01 / 0.001），不再用 1 − p：
    前者是「这批数据能否支持异常」的判据，后者只是它的补数，被当成置信度
    会把 p = 0.15 读成「85% 置信」。
    """
    dropped = (
        var_dim is not None
        and not var_dim.get("insufficient")
        and var_dim["p_value"] < GATE_P
        and var_dim["var_ratio"] > GATE_VAR_RATIO
    )

    if not dropped:
        if delta_mr >= ALERT_DELTA_MR:
            return "△ 存在突变，性质不明", f"一致率 +{delta_mr:.1f}pp 但波动没有变小，建议人工复核"
        return "✓ 自然进步", "成绩提升但波动没有变小，符合自然进步特征"

    share = f"{significant}/{total} 维度显著"
    if combined_p >= 0.05:
        return "△ 存在异常信号", f"方差下降通过门控，但整体检验不显著（p={combined_p:.2f}，校正后 {share}）"
    if combined_p >= 0.01:
        return "轻微异常", f"整体检验显著但幅度有限（p={combined_p:.3f}，{share}），建议关注"
    if combined_p >= 0.001:
        return "高度疑似", f"整体检验高度显著（p={combined_p:.4f}，{share}），疑似 AI 辅助"
    return "极高置信", f"整体检验极显著（p={combined_p:.4f}，{share}），极高概率存在 AI 辅助"


def analyze(games: list[dict], *, min_window: int = DEFAULT_MIN_WINDOW) -> dict:
    """输入 dataset 层的 games 列表，输出自查结论（可直接 JSON 化）。"""
    usable, mr, rating = _series(games)
    n = len(usable)
    need = max(min_window, MIN_VERDICT_SEGMENT) * 2
    if n < need:
        return {"error": f"数据不足（{n} 局，判定至少需要 {need} 局）", "n": n}

    fulltime = _fulltime(mr, rating)
    cp = find_changepoint(mr, max(min_window, MIN_VERDICT_SEGMENT))

    dims: dict[str, dict] = {}
    confidence = 0.0
    combined_p = 1.0
    significant = 0
    chi2 = 0.0
    changepoint = {"idx": -1, "delta": 0.0, "p": 1.0, "cohenD": 0.0, "time": None}

    if cp["idx"] >= 0:
        i = cp["idx"]
        mr_before, mr_after = mr[:i], mr[i:]
        rat_before = rating[:i][rating[:i] > 0]
        rat_after = rating[i:][rating[i:] > 0]

        changepoint = {
            "idx": i,
            "delta": cp["delta"],
            "p": cp["p"],
            "cohenD": cp["cohenD"],
            "time": usable[i]["startTime"],
            "nBefore": i,
            "nAfter": n - i,
            "mrBefore": float(np.mean(mr_before)),
            "mrAfter": float(np.mean(mr_after)),
            "ratingBefore": float(np.mean(rat_before)) if len(rat_before) else 0.0,
            "ratingAfter": float(np.mean(rat_after)) if len(rat_after) else 0.0,
        }

        dims = {
            "dim1": _mean_shift(rat_before, rat_after),
            "dim2": _mean_shift(mr_before, mr_after),
            # 方差塌缩是判定的门控项，样本不足时宁可判「无法认定」，
            # 也不能让小尾段把整条结论带偏。
            "dim3": (
                _variance_drop(mr_before, mr_after)
                if min(len(mr_before), len(mr_after)) >= MIN_VERDICT_SEGMENT
                else _insufficient(var_ratio=None)
            ),
            "dim4": _high_rate_rise(rat_before, rat_after),
        }
        usable_dims = [d for d in dims.values() if not d.get("insufficient")]
        chi2, combined_p = _fisher([d["p_value"] for d in usable_dims])
        # 1 − p 只作兼容字段保留，判定不再用它
        confidence = 1.0 - combined_p
        significant = sum(1 for q in _bh([d["p_value"] for d in usable_dims]) if q < 0.05)

    if fulltime["is_fulltime"]:
        grade = "⚠ 疑似全程 AI 辅助"
        description = (
            f"三项全部达标（一致率 {fulltime['mean_mr']:.1f}% / "
            f"rating {fulltime['mean_rating']:.1f} / 高分局占比 {fulltime['high_pct']:.1f}%）"
        )
    else:
        grade, description = _verdict(
            combined_p,
            dims.get("dim3"),
            changepoint["delta"] if cp["idx"] >= 0 else 0.0,
            significant,
            len([d for d in dims.values() if not d.get("insufficient")]) or 4,
        )

    return {
        "n": n,
        "firstTime": usable[0]["startTime"],
        "lastTime": usable[-1]["startTime"],
        "meanMr": float(np.mean(mr)),
        "meanRating": float(np.mean(rating[rating > 0])) if (rating > 0).any() else None,
        "fulltime": fulltime,
        "changepoint": changepoint,
        "dims": dims,
        "chi2": chi2,
        "p": combined_p,
        "confidence": confidence,
        "significantDims": significant,
        "grade": grade,
        "description": description,
        "gate": {
            "varRatio": (dims.get("dim3") or {}).get("var_ratio"),
            "p": (dims.get("dim3") or {}).get("p_value"),
            "threshold": GATE_VAR_RATIO,
        },
    }


def for_dataset(games: list[dict]) -> dict:
    """转成前端消费的形状（字段名与 web/app.js 约定一致）。"""
    result = analyze(games)
    if "error" in result:
        return {"error": result["error"]}

    cp = result["changepoint"]
    dims = [
        {
            "key": key,
            "label": DIM_LABELS[key],
            "p": num(dim.get("p_value"), 6),
            "insufficient": bool(dim.get("insufficient")),
            "detail": clean(
                {
                    k: v
                    for k, v in dim.items()
                    if k
                    in (
                        "delta", "cohen_d", "var_ratio", "mean_before", "mean_after",
                        "k", "m", "p0", "rate_after",
                    )
                }
            ),
        }
        for key, dim in result["dims"].items()
    ]

    return {
        "n": result["n"],
        "grade": result["grade"],
        "description": result["description"],
        "p": num(result["p"], 4),
        "confidence": num(result["confidence"], 4),
        "significantDims": result["significantDims"],
        "meanMr": num(result["meanMr"], 2),
        "fulltime": clean(result["fulltime"]),
        "changepoint": {
            "idx": cp["idx"],
            "delta": num(cp["delta"], 2),
            "p": num(cp["p"], 6),
            "cohenD": num(cp["cohenD"], 3),
            "time": cp["time"],
            "nBefore": cp.get("nBefore"),
            "nAfter": cp.get("nAfter"),
            "mrBefore": num(cp.get("mrBefore"), 2),
            "mrAfter": num(cp.get("mrAfter"), 2),
            "ratingBefore": num(cp.get("ratingBefore"), 2),
            "ratingAfter": num(cp.get("ratingAfter"), 2),
        },
        "dims": dims,
        "gate": clean(result["gate"]),
    }


def format_report(result: dict) -> str:
    """命令行可读版，便于不开浏览器时直接看结论。"""
    if "error" in result:
        return f"✗ {result['error']}"

    def sig(p: float) -> str:
        if p < 0.001:
            return "显著 ***"
        if p < 0.01:
            return "显著 **"
        if p < 0.05:
            return "显著 *"
        return "不显著"

    lines = [
        f"样本 {result['n']} 局  {datetime.fromisoformat(result['firstTime']).date()} → "
        f"{datetime.fromisoformat(result['lastTime']).date()}",
        f"全局一致率 {result['meanMr']:.2f}%   平均 rating {result['meanRating'] or 0:.2f}",
        "",
    ]

    ft = result["fulltime"]
    hits = sum([ft["hit_mr"], ft["hit_rating"], ft["hit_pct"]])
    lines.append(
        f"全程判定：{hits}/3 达标"
        f"（一致率 {ft['mean_mr']:.1f}% / rating {ft['mean_rating']:.1f} / "
        f"高分局 {ft['high_pct']:.1f}%）"
    )

    cp = result["changepoint"]
    if cp["idx"] < 0:
        lines.append("变点：未检出")
    else:
        lines.append(
            f"变点：{datetime.fromisoformat(cp['time']).strftime('%Y-%m-%d')}  "
            f"{cp['nBefore']} → {cp['nAfter']} 局，一致率 {cp['mrBefore']:.2f}% → {cp['mrAfter']:.2f}%"
            f"（Δ {cp['delta']:+.2f}pp，p={cp['p']:.4f}）"
        )

    for key, label in DIM_LABELS.items():
        dim = result["dims"].get(key)
        if not dim:
            continue
        if dim.get("insufficient"):
            lines.append(f"  {label}：样本不足")
            continue
        extra = ""
        if key == "dim3":
            extra = f"，方差比 {dim['var_ratio']:.2f}"
        elif key == "dim4":
            extra = f"，高分局 {dim['k']}/{dim['m']}"
        elif "delta" in dim:
            extra = f"，Δ {dim['delta']:+.2f}"
        lines.append(f"  {label}：p={dim['p_value']:.4g} [{sig(dim['p_value'])}]{extra}")

    lines.append("")
    lines.append(f"结论：{result['grade']} — {result['description']}")
    lines.append("说明：统计筛查，不构成判定；仅在本人数据上运行。")
    return "\n".join(lines)
