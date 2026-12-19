"""命令行入口：``python -m majoul <命令>``。

    crawl    抓取牌谱清单
    sync     一条命令跑完：crawl → batch → reports → decisions → dataset → report
    review   跑 Mortal 评分（单进程）
    batch    并发跑谱 + 多轮自动重试
    reports  从报告 JSON 回填牌效率统计（不花钱）
    decisions 从报告 JSON 提取逐手偏离摘要（不花钱）
    baseline  抓牌谱屋公开的段位聚合基准（不花钱）
    dataset  生成 dataset.json
    audit    检查数据源与 dataset 是否对齐
    datasets 扫描多份数据集并生成前端索引（多数据集切换）
    three    抓三麻聚合数据（无逐局记录）
    report   打包单文件 report.html
    sample   生成合成数据集
    mcp      启动本地 MCP 分析与同步服务（stdio）

每个子命令都支持 ``--help``。
"""

from __future__ import annotations

import argparse
import sys

from . import __version__

COMMANDS = (
    "crawl", "sync", "review", "batch", "reports", "decisions",
    "baseline", "dataset", "datasets", "audit", "report", "sample", "three", "mcp",
)


def _dispatch(command: str, argv: list[str]) -> int:
    # 延迟导入：只跑 dataset/report 时不必加载 selenium
    if command == "crawl":
        from .crawl import main as run
    elif command == "sync":
        from .sync import main as run
    elif command == "review":
        from .review import main as run
    elif command == "batch":
        from .batch import main as run
    elif command == "reports":
        from .reports import main as run
    elif command == "decisions":
        from .decisions import main as run
    elif command == "baseline":
        from .baseline import main as run
    elif command == "dataset":
        from .dataset import main as run
    elif command == "datasets":
        from .datasets import main as run
    elif command == "three":
        from .three import main as run
    elif command == "audit":
        from .audit import main as run
    elif command == "report":
        from .report import main as run
    elif command == "mcp":
        from .mcp_server import main as run
    else:
        from .sample import main as run
    return run(argv)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    # 命令在最前面时直接交给子命令解析器，这样 `majoul crawl -h` 显示的是
    # 抓取参数的帮助，而不是顶层帮助
    if argv and argv[0] in COMMANDS:
        return _dispatch(argv[0], argv[1:])

    parser = argparse.ArgumentParser(
        prog="python -m majoul",
        description="雀魂对局分析台",
        epilog="示例数据：sample → dataset --data-dir data/sample → report；"
        "真实数据：crawl → batch → dataset → report。",
    )
    parser.add_argument("command", choices=COMMANDS, help="要执行的子命令")
    parser.add_argument("--version", action="version", version=f"majoul {__version__}")
    args = parser.parse_args(argv)
    return _dispatch(args.command, [])


if __name__ == "__main__":
    sys.exit(main())
