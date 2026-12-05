"""扫描 ``web/data`` 下的数据集，生成前端用的索引 ``index.json``。

多份数据集是「朋友之间分享」这个场景的直接需求：每个人各自跑一遍管线，
把 `dataset.json` 放到 `web/data/` 下（默认名 `dataset.json`，第二份起用
`dataset-<名字>.json`），再跑一次本命令，页面侧栏就会出现切换器。

索引总是写出来（只要有数据集），即使只有一份：前端靠它判断要不要显示切换器，
而「文件不存在就 404 一次」会把控制台刷红，让人以为页面坏了。只有一份时切换器
隐藏，索引本身只是一个小文件。

索引里只放页面需要的摘要：文件名、玩家名、局数、数据截至时间、是否主数据集。
局数之外的统计一律不进索引，否则就要维护第二套口径，迟早和 dataset 里的对不上。

排序按「最近还在打」，但默认打开哪一份由 ``primary`` 决定（``dataset.json``）：
按排序取第一份的话，朋友昨天打两局就会把主人的页面顶掉。
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from .config import WEB_DIR

INDEX_NAME = "index.json"


def _summary(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    if not isinstance(data, dict) or "games" not in data:
        return None
    stats = data.get("stats") or {}
    player = data.get("player") or {}
    return {
        "file": f"data/{path.name}",
        # 主数据集固定是 dataset.json；三麻的对应 dataset-3p.json。
        # 其余是别人的：页面默认打开主数据集，不按「谁最近在打」排
        "primary": path.name in ("dataset.json", "dataset-3p.json"),
        # 4p / 3p：三麻没有逐局记录，页面只保留总览，靠这个字段分组与裁剪导航
        "variant": data.get("variant") or "4p",
        "name": player.get("name") or path.stem,
        "sapkId": player.get("sapkId"),
        "games": stats.get("total") or len(data.get("games") or []),
        "analyzed": stats.get("analyzed"),
        "lastGame": stats.get("lastGame"),
        "importedAt": data.get("importedAt"),
        "model": data.get("model"),
        "roomLabel": data.get("roomLabel"),
    }


def scan(web_dir: Path = WEB_DIR) -> list[dict]:
    """列出 ``web/data/dataset*.json``，按数据截至时间倒序（最近还在打的排前面）。"""
    data_dir = web_dir / "data"
    if not data_dir.exists():
        return []
    items = [s for p in sorted(data_dir.glob("dataset*.json")) if (s := _summary(p))]
    items.sort(key=lambda s: s.get("lastGame") or "", reverse=True)
    return items


def write(web_dir: Path = WEB_DIR) -> Path | None:
    items = scan(web_dir)
    target = web_dir / "data" / INDEX_NAME
    if not items:
        # 一份数据集都没有时不留索引，否则页面会拿一份指向不存在文件的清单
        target.unlink(missing_ok=True)
        return None
    payload = {
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "datasets": items,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return target


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m majoul datasets",
        description="扫描 web/data 下的 dataset*.json 并生成前端索引（多数据集切换用）",
    )
    ap.add_argument("--web-dir", type=Path, default=WEB_DIR)
    args = ap.parse_args(argv)

    items = scan(args.web_dir)
    print(f"发现 {len(items)} 份数据集：", flush=True)
    for item in items:
        print(f"  {item['file']:28s} {item['name']}  {item['games']} 局  截至 {item['lastGame']}")

    target = write(args.web_dir)
    if target is None:
        print("\n没有可索引的数据集，先跑 `python -m majoul dataset`。", flush=True)
    elif len(items) < 2:
        print(f"\n已写入索引 {target}（只有一份数据集，页面不会显示切换器）", flush=True)
    else:
        print(f"\n已写入索引 {target}（页面侧栏会出现切换器）", flush=True)
    return 0
