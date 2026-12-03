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
from pathlib import Path

from . import audit, batch, crawl, dataset, datasets, decisions, report, reports
from .config import WEB_DIR, Settings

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


def run(
    settings: Settings,
    *,
    do_crawl: bool = True,
    do_report: bool = True,
    workers: int = batch.DEFAULT_WORKERS,
    rounds: int = 3,
    limit: int = 0,
    strict: bool = False,
    out: Path | None = None,
    report_out: Path | None = None,
) -> int:
    data_dir = settings.data_dir
    started_all = time.time()
    total_steps = 6

    # ── 1 抓取 ──
    started = _step(1, total_steps, "抓取牌谱清单")
    if do_crawl:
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

    # ── 3 牌效率回填（不花钱，只读静态报告 JSON）──
    started = _step(3, total_steps, "回填牌效率统计")
    reports.run(data_dir, workers=workers)
    print(f"  用时 {_elapsed(started)}", flush=True)

    # ── 4 逐手偏离 ──
    started = _step(4, total_steps, "回填逐手偏离")
    decisions.run(data_dir, workers=workers)
    print(f"  用时 {_elapsed(started)}", flush=True)

    # ── 5 生成 dataset ──
    started = _step(5, total_steps, "生成 dataset.json")
    built = dataset.run(settings, out=out or dataset.DEFAULT_OUT)
    print(f"  用时 {_elapsed(started)}", flush=True)

    # ── 6 打包单文件报表 ──
    started = _step(6, total_steps, "打包 report.html")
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
    ap.add_argument("--no-crawl", action="store_true", help="跳过抓取，只补评分与产物")
    ap.add_argument("--no-report", action="store_true", help="不打包 report.html")
    ap.add_argument("--workers", type=int, default=batch.DEFAULT_WORKERS, help=f"并发进程数（上限 {batch.MAX_WORKERS}）")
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
        workers=args.workers,
        rounds=args.rounds,
        limit=args.limit,
        strict=args.strict,
        out=out,
        report_out=args.report_out,
    )
