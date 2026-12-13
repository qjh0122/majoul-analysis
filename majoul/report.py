"""把 ``web/`` 打包成单个自包含 HTML。

为什么要打包：``web/index.html`` 走 ES module + fetch，在 ``file://`` 下会被同源策略拦住
（白屏），必须起本地服务才能开发；而日常查看、发给他人都希望双击就能开。
所以源码保持多文件，交付物内联成一个文件。

内联内容：样式表、ECharts、``web/js/*.js``（经 ``bundle.py`` 拼成一段）、dataset.json。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .bundle import bundle
from .config import REPORT_FILE, WEB_DIR


def build(dataset: Path, out: Path = REPORT_FILE) -> Path:
    html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
    css = (WEB_DIR / "styles.css").read_text(encoding="utf-8")
    echarts = (WEB_DIR / "vendor" / "echarts.min.js").read_text(encoding="utf-8")
    # 源码是 ESM 模块，内联后浏览器不会再解析相对 import，必须先拼成一个脚本
    app = bundle(WEB_DIR / "js" / "main.js")
    data = json.loads(Path(dataset).read_text(encoding="utf-8"))

    replacements = {
        '<link rel="stylesheet" href="styles.css">': f"<style>\n{css}\n</style>",
        '<script src="vendor/echarts.min.js"></script>': f"<script>\n{echarts}\n</script>",
    }
    for old, new in replacements.items():
        if old not in html:
            raise SystemExit(f"index.html 里找不到待替换的标记：{old}")
        html = html.replace(old, new)

    tag = '<script type="module" src="js/main.js"></script>'
    if tag not in html:
        raise SystemExit(f"index.html 里找不到待替换的标记：{tag}")

    html = html.replace(
        tag,
        "<script>window.__DATASET__ = "
        + json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
        + ";</script>\n<script>\n"
        + app
        + "\n</script>",
    )

    out.write_text(html, encoding="utf-8")
    size = out.stat().st_size / 1024 / 1024
    stats = data.get("stats", {})
    print(
        f"已生成 {out}（{size:.1f} MB，{stats.get('total', 0)} 局，"
        f"已分析 {stats.get('analyzed', 0)} 局）",
        flush=True,
    )
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m majoul report", description="打包单文件报表")
    ap.add_argument("--dataset", type=Path, default=WEB_DIR / "data" / "dataset.json")
    ap.add_argument("--out", type=Path, default=REPORT_FILE)
    args = ap.parse_args(argv)

    if not args.dataset.exists():
        raise SystemExit(f"找不到 {args.dataset}，先运行 `python -m majoul dataset`")
    build(args.dataset, args.out)
    return 0
