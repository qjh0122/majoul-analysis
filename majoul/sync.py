"""一条命令跑完数据管线。

    sync = crawl → batch → reports → decisions → dataset → report

单独命令都还在，sync 只是把它们按顺序串起来，外加两件不写在这里就会忘的事：

* **兜底合并**：batch 自己会在任意退出路径上合并分片，但如果是上一次中断留下的
  残片，sync 会先合一次再判断还缺哪些局——否则「缺 1 局」永远修不好。
* **缺分不阻塞**：mjai 是公益服务，偶尔某一局就是跑不出来。缺分局不该让整条
  管线停在中间，dataset 会照常生成，只是在末尾把它们列出来。

设计上有一个刻意的取舍：sync 不做「全有或全无」。它每一步都是增量的、可重复跑的，
中断后重新执行会从断点继续，不需要人工清理任何 CSV。
"""

from __future__ import annotations

import argparse
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import requests

from . import (
    audit,
    batch,
    crawl,
    dataset,
    datasets,
    decisions,
    fetchcache,
    report,
    reports,
    three,
)
from .config import WEB_DIR, Settings

_MODES_4P = {"16": "Throne", "15": "Throne East", "12": "Jade", "11": "Jade East", "9": "Gold", "8": "Gold East"}
_MODES_3P = {"26": "Throne", "25": "Throne East", "24": "Jade", "23": "Jade East", "22": "Gold", "21": "Gold East"}


def discover_mode_deltas(
    player_id: int, data_dir: Path, variant: str = "4p", timeout: int = 15
) -> list[dict]:
    """免费查牌谱屋聚合接口，返回远端局数大于本地清单（或探测失败兜底）的房间增量明细。"""
    is_3p = variant == "3p"
    api = "https://5-data.amae-koromo.com/api/v2/pl3" if is_3p else "https://5-data.amae-koromo.com/api/v2/pl4"
    table = _MODES_3P if is_3p else _MODES_4P
    csv_path = data_dir / ("paipu_list_3p.csv" if is_3p else "paipu_list.csv")
    local_counts: dict[str, int] = {}
    for row in batch.read_rows(csv_path):
        room = (row.get("room") or "").strip()
        local_counts[room] = local_counts.get(room, 0) + 1

    start, end = 1262304000000, int(time.time() * 1000)
    ua = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    deltas: list[dict] = []
    for mode, room in table.items():
        local_cnt = local_counts.get(room, 0)
        room_label = dataset.ROOM_LABEL.get(room, room)
        try:
            resp = requests.get(f"{api}/player_stats/{player_id}/{start}/{end}?mode={mode}", headers=ua, timeout=timeout)
            if resp.status_code == 404:
                # 牌谱屋对从未打过的房间返回 404（即 0 局），不是接口故障
                continue
            if resp.status_code != 200:
                print(f"  模式 {mode}（{room}）探测返回 HTTP {resp.status_code}，按有增量处理", flush=True)
                deltas.append(
                    {
                        "mode": mode,
                        "room": room,
                        "room_label": room_label,
                        "local": local_cnt,
                        "remote": None,
                        "delta": None,
                        "fallback": True,
                        "reason": f"HTTP {resp.status_code}",
                    }
                )
                continue
            remote = int(resp.json().get("count") or 0)
        except (requests.RequestException, ValueError):
            print(f"  模式 {mode}（{room}）探测失败，按有增量处理", flush=True)
            deltas.append(
                {
                    "mode": mode,
                    "room": room,
                    "room_label": room_label,
                    "local": local_cnt,
                    "remote": None,
                    "delta": None,
                    "fallback": True,
                    "reason": "request_failed",
                }
            )
            continue
        if remote > local_cnt:
            deltas.append(
                {
                    "mode": mode,
                    "room": room,
                    "room_label": room_label,
                    "local": local_cnt,
                    "remote": remote,
                    "delta": remote - local_cnt,
                    "fallback": False,
                }
            )
    return deltas


def discover_modes(player_id: int, data_dir: Path, variant: str = "4p", timeout: int = 15) -> list[str]:
    """免费查牌谱屋聚合接口，只返回远端局数大于本地清单的增量模式码。"""
    return [item["mode"] for item in discover_mode_deltas(player_id, data_dir, variant=variant, timeout=timeout)]

# 缺分对局在末尾最多列出多少条，避免刷屏
SHOW_MISSING = 10


def _step(index: int, total: int, title: str) -> float:
    print(f"\n{'=' * 4} [{index}/{total}] {title} {'=' * 4}", flush=True)
    return time.time()


def _elapsed(started: float) -> str:
    seconds = time.time() - started
    return f"{seconds:.0f} 秒" if seconds < 90 else f"{seconds / 60:.1f} 分"


def _missing(data_dir: Path) -> list[dict]:
    """牌谱清单里有、但还没有评分的对局。"""
    paipu = batch.read_rows(data_dir / "paipu_list.csv")
    done = batch.done_uuids(data_dir)
    return [row for row in paipu if row["uuid"] not in done]


def _backfill(data_dir: Path, *, workers: int = 4) -> None:
    """单遍下载静态报告 JSON，同时回填牌效率、逐手偏离与巡目统计。

    以前 reports 与 decisions 分两趟跑，受 60 条缓存上限影响，超过 60 局时
    第二趟命中率为 0%；合并成单遍后每局只下载一次，且每 50 局落盘、不驻留内存。
    """
    results = reports.read_csv(data_dir / "mortal_results.csv")
    if not results:
        print("  没有评分记录，跳过回填", flush=True)
        return

    out_stats = data_dir / "mortal_stats.csv"
    out_dec = data_dir / "mortal_decisions.csv"
    out_junme = data_dir / "mortal_junme.csv"
    out_skills = data_dir / "mortal_skills.csv"

    existing_stats = reports.read_csv(out_stats)
    done_stats = reports.done_uuids(out_stats)
    if existing_stats and done_stats:
        if reports.upgrade_header(out_stats):
            print("  统计表头已原地升级（保留全部历史行）", flush=True)
    if existing_stats and not done_stats:
        out_stats.unlink()
        print("  统计表核心 schema 已更新，全量重取", flush=True)
    existing_dec = decisions.read_csv(out_dec)
    done_dec = decisions.done_uuids(out_dec)
    if existing_dec and done_dec:
        if decisions.upgrade_header(out_dec, decisions.FIELDS):
            print("  逐手表头已原地升级（保留全部历史行）", flush=True)
        if out_skills.exists() and decisions.upgrade_header(out_skills, decisions.SKILL_FIELDS):
            print("  四维画像表头已原地升级（保留全部历史行）", flush=True)
    if (existing_dec and not done_dec) or (done_dec and not out_skills.exists()):
        out_dec.unlink(missing_ok=True)
        out_junme.unlink(missing_ok=True)
        out_skills.unlink(missing_ok=True)
        done_dec = set()
        print("  逐手表核心 schema 已更新，全量重取", flush=True)

    todo = [
        r for r in results
        if (r["uuid"] not in done_stats or r["uuid"] not in done_dec)
        and reports.report_json_url(r.get("report_url"))
    ]
    print(
        f"  总评分 {len(results)}  牌效率已取 {len(done_stats)}  逐手已取 {len(done_dec)}  "
        f"本次待取 {len(todo)}",
        flush=True,
    )
    if not todo:
        return

    def work(row: dict) -> tuple[str, dict | None, dict | None]:
        uid = row["uuid"]
        url = reports.report_json_url(row.get("report_url"))
        doc = fetchcache.download(reports._session(), url) if url else None
        if not doc:
            return uid, None, None
        st = ({**s, "uuid": uid} if (s := reports.derive(doc)) else None) if uid not in done_stats else None
        dc = decisions.derive(doc) if uid not in done_dec else None
        return uid, st, dc

    buf_stats: list[dict] = []
    buf_dec: list[dict] = []
    buf_junme: list[dict] = []
    buf_skills: list[dict] = []
    ok_stats = ok_dec = 0

    def flush() -> None:
        if buf_stats:
            reports.append_rows(out_stats, buf_stats)
            buf_stats.clear()
        if buf_dec:
            decisions.append_rows(out_dec, decisions.FIELDS, buf_dec)
            buf_dec.clear()
        if buf_junme:
            decisions.append_rows(out_junme, decisions.JUNME_FIELDS, buf_junme)
            buf_junme.clear()
        if buf_skills:
            decisions.append_rows(out_skills, decisions.SKILL_FIELDS, buf_skills)
            buf_skills.clear()

    try:
        eff_workers = batch.resolve_workers(len(todo), workers)
        with ThreadPoolExecutor(max_workers=eff_workers) as pool:
            for n, (uid, st, dc) in enumerate(pool.map(work, todo), 1):
                if st:
                    buf_stats.append(st)
                    ok_stats += 1
                if dc is not None:
                    devs = dc["deviations"]
                    if devs:
                        buf_dec.extend({**d, "uuid": uid} for d in devs)
                    else:
                        buf_dec.append({f: "" for f in decisions.FIELDS} | {"uuid": uid, "junme": -1})
                    buf_junme.extend(
                        {"uuid": uid, "junme": j, "decisions": d, "deviations": v}
                        for j, d, v in dc["junme"]
                    )
                    buf_skills.extend(
                        {
                            "uuid": uid,
                            "kind": k,
                            "decisions": d,
                            "matches": m,
                            "q_loss_sum": ql,
                            "blunders": bl,
                            "over_act": ov,
                            "under_act": un,
                        }
                        for k, d, m, ql, bl, ov, un in dc.get("skills") or []
                    )
                    ok_dec += 1
                if n % 50 == 0:
                    flush()
        flush()
    finally:
        fetchcache.clear()
    print(f"  回填完成：牌效率 +{ok_stats} 局，逐手 +{ok_dec} 局", flush=True)


def run(
    settings: Settings,
    *,
    do_crawl: bool = True,
    do_report: bool = True,
    auto_modes: bool = False,
    with_3p: bool = False,
    workers: int = batch.AUTO_WORKERS,
    rounds: int = 3,
    limit: int = 0,
    strict: bool = False,
    out: Path | None = None,
    report_out: Path | None = None,
) -> int:
    data_dir = settings.data_dir
    started_all = time.time()
    total_steps = 6 if with_3p else 5

    # ── 1 抓取 ──
    started = _step(1, total_steps, "抓取牌谱清单")
    if do_crawl:
        if auto_modes and settings.player_id:
            inc = discover_modes(settings.player_id, data_dir, "4p")
            if inc:
                print(f"  自动探测增量模式（四麻）：{','.join(inc)}", flush=True)
                crawl.run(replace(settings, modes=tuple(inc)))
            else:
                print("  四麻无新增对局，跳过抓取", flush=True)
        else:
            crawl.run(settings)
        print(f"  用时 {_elapsed(started)}", flush=True)
    else:
        print("  跳过（--no-crawl）", flush=True)

    # ── 2 评分 ──
    started = _step(2, total_steps, "跑 Mortal 评分")
    # 上一次中断可能留下分片：先合一次，才知道到底还缺哪些局
    batch.merge(data_dir)
    pending = _missing(data_dir)
    if pending:
        batch.run(settings, workers=workers, rounds=rounds, limit=limit)
    else:
        print("  没有待评分的对局", flush=True)
    print(f"  用时 {_elapsed(started)}", flush=True)

    # ── 3 单遍回填：牌效率 + 逐手偏离 + 巡目（不花钱，每局只下载一次报告 JSON）──
    started = _step(3, total_steps, "回填牌效率与逐手偏离")
    _backfill(data_dir, workers=workers)
    print(f"  用时 {_elapsed(started)}", flush=True)

    # ── 4 生成 dataset ──
    started = _step(4, total_steps, "生成 dataset.json")
    built = dataset.run(settings, out=out or dataset.DEFAULT_OUT)
    print(f"  用时 {_elapsed(started)}", flush=True)

    # ── 5 打包单文件报表 ──
    started = _step(5, total_steps, "打包 report.html")
    if with_3p and settings.player_id:
        started_3p = _step(6, total_steps, "同步三麻数据")
        inc3 = discover_modes(settings.player_id, data_dir, "3p")
        if do_crawl and inc3:
            print(f"  自动探测增量模式（三麻）：{','.join(inc3)}", flush=True)
            crawl.run(replace(settings, modes=tuple(inc3)))
        elif do_crawl:
            print("  三麻无新增逐局，直接刷新聚合", flush=True)
        three.build(settings.player_id, data_dir=data_dir)
        print(f"  用时 {_elapsed(started_3p)}", flush=True)
    # 多份数据集时更新切换索引；只有一份时这一步会自动删掉旧索引
    index = datasets.write(WEB_DIR)
    if index:
        print(f"  数据集索引 → {index.name}", flush=True)
    if do_report:
        report.build(built, report_out or report.REPORT_FILE)
        print(f"  用时 {_elapsed(started)}", flush=True)
    else:
        print("  跳过（--no-report）", flush=True)

    # ── 数据对齐审计 ──
    check = audit.audit(data_dir, built)
    print("\n" + check.text())

    # ── 小结 ──
    missing = _missing(data_dir)
    print(f"\n{'─' * 48}\n管线完成，总用时 {_elapsed(started_all)}")
    if missing:
        print(f"仍有 {len(missing)} 局没有评分（dataset 已生成，这些局不计入评分相关图表）：")
        for row in missing[:SHOW_MISSING]:
            print(f"  {row['uuid']}  {row.get('start_time')}  {row.get('room')}")
        if len(missing) > SHOW_MISSING:
            print(f"  … 另有 {len(missing) - SHOW_MISSING} 局")
        print("  重跑 `python -m majoul sync --no-crawl` 会只补这几局。")
        if not check.ok:
            return 3
        return 2 if strict else 0
    if not check.ok:
        print("数据对齐检查未通过，见上方错误项。")
        return 3
    print("全部对局已分析完成。")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m majoul sync",
        description="一条命令跑完：crawl → batch → reports → decisions → dataset → report",
    )
    ap.add_argument("--data-dir", type=Path, default=None, help="数据目录，省略时按玩家 ID 取 data/<id>")
    ap.add_argument("--player-id", type=int, default=None, help="牌谱屋玩家 ID；换人跑时用它，不必改 .env")
    ap.add_argument("--player-name", default=None, help="报表显示名，省略时沿用数据集里的名字或 ID")
    ap.add_argument("--modes", default=None, help="要抓的房间码，逗号分隔（9 金南 / 12 玉南 / 16 王座南）")
    ap.add_argument("--auto-modes", action="store_true", help="自动探测牌谱屋增量房间码，只抓有新增对局的模式")
    ap.add_argument("--with-3p", action="store_true", help="同步探测并更新同一账号的三麻数据与索引")
    ap.add_argument("--no-crawl", action="store_true", help="跳过抓取，只补评分与产物")
    ap.add_argument("--no-report", action="store_true", help="不打包 report.html")
    ap.add_argument(
        "--workers",
        type=int,
        default=batch.AUTO_WORKERS,
        help=f"并发进程数，0 为按待跑局数自动分档（默认 0，上限 {batch.MAX_WORKERS}）",
    )
    ap.add_argument("--rounds", type=int, default=3, help="评分重试轮数")
    ap.add_argument("--limit", type=int, default=0, help="本次最多评多少局，0 为全部")
    ap.add_argument("--strict", action="store_true", help="仍有缺分时以退出码 2 结束（供自动化判断）")
    ap.add_argument("--out", type=Path, default=None, help="dataset.json 输出路径")
    ap.add_argument("--report-out", type=Path, default=None, help="report.html 输出路径")
    args = ap.parse_args(argv)

    settings = Settings.load(
        player_id=args.player_id,
        player_name=args.player_name,
        data_dir=args.data_dir,
        modes=args.modes,
    )
    # 用 --player-id 换人时，产物跟着 ID 走：dataset-<id>.json。
    # 主数据集仍叫 dataset.json，前端靠它判断默认打开哪一份。
    out = args.out
    if out is None and args.player_id and args.player_id != Settings.load().player_id:
        out = WEB_DIR / "data" / f"dataset-{args.player_id}.json"
    return run(
        settings,
        do_crawl=not args.no_crawl,
        do_report=not args.no_report,
        auto_modes=args.auto_modes,
        with_3p=args.with_3p,
        workers=args.workers,
        rounds=args.rounds,
        limit=args.limit,
        strict=args.strict,
        out=out,
        report_out=args.report_out,
    )
