"""跑谱编排：把待办切给 N 个进程，各自独立浏览器，结束后合并。

为什么用多进程：一个 Selenium driver 绑定一个浏览器实例，多线程共享会互相干扰；
每个 worker 用独立的 user-data-dir，Chromium 才不会因为配置目录被占用而启动失败。

多轮重试：每轮重新计算差集（清单 − 已有评分）。失败局不会写入合并结果，
所以下一轮自然回到队列里。默认跑 3 轮，通常第 2 轮就清空。

并发上限默认 2：mjai 是公益服务，多开几路对自己快一点，对别人就是排队。
"""

from __future__ import annotations

import argparse
import csv
import os
import subprocess
import sys
import time
from pathlib import Path

from .config import ROOT, Settings
from .review import FIELDS

AUTO_WORKERS = 0
AUTO_MAX_WORKERS = 3
DEFAULT_WORKERS = 2
MAX_WORKERS = 4
HARD_MAX_WORKERS = 5
STAGGER_SECONDS = 2.0


def effective_max_workers(*, auto: bool = False) -> int:
    """读取可选环境变量 MAJOUL_MAX_WORKERS（1..5）；未配置时自动上限 3，手动上限 4。"""
    raw = (os.environ.get("MAJOUL_MAX_WORKERS") or "").strip()
    if raw:
        try:
            return max(1, min(int(raw), HARD_MAX_WORKERS))
        except ValueError:
            pass
    return AUTO_MAX_WORKERS if auto else MAX_WORKERS


def resolve_workers(
    todo_count: int,
    workers: int = AUTO_WORKERS,
    *,
    max_workers: int | None = None,
) -> int:
    """按待处理局数动态分档（workers <= 0）或应用手动指定并发数（workers > 0）。"""
    is_auto = workers <= 0
    cap = (
        max(1, min(int(max_workers), HARD_MAX_WORKERS))
        if max_workers is not None
        else effective_max_workers(auto=is_auto)
    )
    if todo_count <= 0:
        return 1
    if not is_auto:
        return max(1, min(int(workers), cap, todo_count))
    if todo_count <= 1:
        chosen = 1
    elif todo_count <= 8:
        chosen = 2
    elif todo_count <= 15:
        chosen = 3
    elif todo_count <= 40:
        chosen = 4
    else:
        chosen = 5
    return max(1, min(chosen, cap, todo_count))


def read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return [r for r in csv.DictReader(handle) if r.get("uuid")]


def done_uuids(data_dir: Path) -> set[str]:
    done: set[str] = set()
    for path in [data_dir / "mortal_results.csv", *sorted(data_dir.glob("mortal_results_*.csv"))]:
        for row in read_rows(path):
            if row.get("rating"):
                done.add(row["uuid"])
    return done


def _header(path: Path) -> list[str]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return next(csv.reader(handle), [])


def merge(data_dir: Path) -> int:
    """把分片合并进主结果，并清掉临时文件。

    合并会按 ``review.FIELDS`` 重写表头，所以先确认没有任何一份文件带了未知列：
    静默 ignore 掉的话，某一轮 review 加了新字段，合并一次就永久丢一列，
    而下游只会看到「这个字段是空的」。
    """
    sources = [data_dir / "mortal_results.csv", *data_dir.glob("mortal_results_w*.csv")]
    unknown: set[str] = set()
    for path in sources:
        unknown |= {c for c in _header(path) if c and c not in FIELDS}
    if unknown:
        raise SystemExit(
            f"结果表里有未知列 {sorted(unknown)}：review.FIELDS 没跟上，合并会丢数据。"
            "先补 FIELDS 再合并。"
        )

    merged: dict[str, dict] = {}
    for path in sources:
        for row in read_rows(path):
            if row.get("rating"):
                merged[row["uuid"]] = row

    target = data_dir / "mortal_results.csv"
    tmp = target.with_suffix(target.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(sorted(merged.values(), key=lambda r: r["start_time"], reverse=True))
    os.replace(tmp, target)

    for path in [*data_dir.glob("mortal_results_w*.csv"), *data_dir.glob("_todo_*.csv")]:
        path.unlink(missing_ok=True)
    return len(merged)


def _launch(
    todo: list[dict],
    data_dir: Path,
    workers: int,
    *,
    stagger: float = STAGGER_SECONDS,
) -> list[tuple[int, list[dict], subprocess.Popen]]:
    """切成 N 份（轮转分配，让各 worker 的时间分布相近），错峰启动各自进程。"""
    n = resolve_workers(len(todo), workers)
    mode_label = "自动分档" if workers <= 0 else "手动指定"
    chunks = [todo[i::n] for i in range(n)]
    stagger_note = f"，错峰 {stagger:.1f}s" if n > 1 and stagger > 0 else ""
    print(f"  本轮 {len(todo)} 局，分给 {n} 个进程（{mode_label}{stagger_note}）", flush=True)

    procs = []
    for i, chunk in enumerate(chunks):
        if i > 0 and stagger > 0:
            time.sleep(stagger)
        todo_path = data_dir / f"_todo_{i}.csv"
        with todo_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(chunk[0].keys()))
            writer.writeheader()
            writer.writerows(chunk)

        cmd = [
            sys.executable, "-u", "-m", "majoul", "review",
            "--input", str(todo_path),
            "--out", str(data_dir / f"mortal_results_w{i}.csv"),
            "--profile", f"review-w{i}",
            "--limit", "0",
            "--sleep", "0.5",
        ]
        procs.append((i, chunk, subprocess.Popen(cmd, cwd=str(ROOT))))
    return procs


def _watch(procs, todo_ids: set[str], data_dir: Path) -> None:
    started = time.time()
    last = 0.0
    try:
        while any(p.poll() is None for _, _, p in procs):
            time.sleep(15)
            if time.time() - last < 100:
                continue
            last = time.time()
            got = sum(
                1
                for i, _, _ in procs
                for row in read_rows(data_dir / f"mortal_results_w{i}.csv")
                if row.get("rating") and row["uuid"] in todo_ids
            )
            elapsed = (time.time() - started) / 60
            rate = got / elapsed if elapsed > 0 else 0
            eta = (len(todo_ids) - got) / rate if rate > 0 else 0
            alive = sum(1 for _, _, p in procs if p.poll() is None)
            print(
                f"  [{elapsed:.1f} 分] 完成 {got}/{len(todo_ids)}  存活进程 {alive}  "
                f"均速 {rate * 60:.0f} 局/时  预计剩余 {eta:.0f} 分",
                flush=True,
            )
    finally:
        # Ctrl-C 时子进程是独立进程，不会跟着退出。Windows 下还需杀整棵进程树，
        # 否则子进程拉起的 msedge.exe 会死锁 .cache/browser/review-w*。
        for _, _, proc in procs:
            if proc.poll() is None:
                if sys.platform == "win32":
                    subprocess.run(
                        ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=False,
                    )
                else:
                    proc.terminate()
        for _, _, proc in procs:
            if proc.poll() is None:
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)


def _rounds(
    settings: Settings,
    paipu: list[dict],
    *,
    workers: int,
    rounds: int,
    limit: int,
    gap: float,
    stagger: float = STAGGER_SECONDS,
) -> int:
    data_dir = settings.data_dir
    done0 = done_uuids(data_dir)
    # --limit 是「本次最多评多少局」的总上限，在轮次外锁定目标集合；
    # 否则多轮重试会每轮各切 limit 局，实际跑掉 rounds × limit 局。
    pool = sorted(
        (r for r in paipu if r["uuid"] not in done0),
        key=lambda r: r["start_time"],
        reverse=True,
    )
    if limit:
        pool = pool[:limit]
    remaining: list[dict] = list(pool)

    for rnd in range(1, max(1, rounds) + 1):
        done = done_uuids(data_dir)
        todo = [r for r in pool if r["uuid"] not in done]

        print(f"\n===== 第 {rnd}/{rounds} 轮 =====")
        print(f"总 {len(paipu)}  已完成 {len(done)}  本轮待跑 {len(todo)}", flush=True)

        if not todo:
            print("\n全部对局已分析完成")
            return 0

        procs = _launch(todo, data_dir, workers, stagger=stagger)
        _watch(procs, {r["uuid"] for r in todo}, data_dir)

        merge(data_dir)
        done_after = done_uuids(data_dir)
        remaining = [r for r in pool if r["uuid"] not in done_after]
        print(f"  本轮结束：累计 {len(done_after)} 局，本批仍缺 {len(remaining)} 局", flush=True)

        if not remaining:
            print("\n全部对局已分析完成")
            return 0
        if rnd < rounds:
            print(f"  {gap:.0f} 秒后重试剩余 {len(remaining)} 局", flush=True)
            time.sleep(gap)

    print(f"\n达到轮数上限，仍有 {len(remaining)} 局未完成：")
    for row in remaining[:20]:
        print(f"  {row['uuid']}  {row.get('start_time')}  {row.get('room')}")
    if len(remaining) > 20:
        print(f"  … 另有 {len(remaining) - 20} 局")
    return 2


def run(
    settings: Settings,
    *,
    workers: int = AUTO_WORKERS,
    rounds: int = 3,
    limit: int = 0,
    gap: float = 10.0,
    stagger: float = STAGGER_SECONDS,
) -> int:
    data_dir = settings.data_dir
    paipu = read_rows(data_dir / "paipu_list.csv")
    if not paipu:
        raise SystemExit(f"找不到牌谱清单：{data_dir / 'paipu_list.csv'}")
    if settings.captcha_key == "":
        print("⚠ 未配置 YESCAPTCHA_KEY，worker 会直接失败。先填 .env 或加 --manual。", flush=True)

    cap = effective_max_workers()
    eff_workers = AUTO_WORKERS if workers <= 0 else max(1, min(workers, cap))

    try:
        return _rounds(
            settings,
            paipu,
            workers=eff_workers,
            rounds=rounds,
            limit=limit,
            gap=gap,
            stagger=stagger,
        )
    finally:
        # 正常结束、达到轮数上限、Ctrl-C —— 三种路径都必须把分片合回主表。
        # 分片只是临时产物：留着它会让 dataset 同时读「主表 + 分片」两个来源，
        # 一旦有人清理了分片，那部分评分就凭空消失。
        total = merge(data_dir)
        print(f"\n已合并分片：{total} 局 → {data_dir / 'mortal_results.csv'}", flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m majoul batch", description="并发跑谱 + 自动重试")
    ap.add_argument(
        "--workers",
        type=int,
        default=AUTO_WORKERS,
        help=f"并发进程数，0 为按待跑局数自动分档（默认 0，自动上限 {AUTO_MAX_WORKERS}，手动上限 {MAX_WORKERS}，可用 MAJOUL_MAX_WORKERS 调至 {HARD_MAX_WORKERS}）",
    )
    ap.add_argument("--rounds", type=int, default=3, help="自动重试轮数")
    ap.add_argument("--limit", type=int, default=0, help="本轮最多跑多少局，0 为全部")
    ap.add_argument("--gap", type=float, default=10.0, help="轮次间隔秒数")
    ap.add_argument("--data-dir", type=Path, default=None)
    args = ap.parse_args(argv)

    settings = Settings.load(data_dir=args.data_dir)
    return run(settings, workers=args.workers, rounds=args.rounds, limit=args.limit, gap=args.gap)
