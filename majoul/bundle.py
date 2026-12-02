"""把 ``web/js`` 下的 ESM 模块拼成一段可直接内联的脚本。

这个项目刻意保持零构建：没有 node_modules、没有打包步骤，源码就是浏览器跑的代码。
代价是 ``majoul report`` 要生成单文件 HTML 时，得自己把模块拼起来——浏览器内联的
``<script type="module">`` 无法再解析相对 import。

这里只实现自己用到的那一小块语法：具名 import + 具名 export。超出范围就报错，
不猜。三个检查项都是「改名后漏改」这类错误的直接来源：

1. 导入的名字必须在目标模块里真的导出；
2. 顶层名在拼接后不能重复（合并到同一作用域会互相覆盖）；
3. 不支持的写法（default import/export、无绑定 import）直接拒绝。
"""

from __future__ import annotations

import re
from pathlib import Path

IMPORT_RE = re.compile(
    r"^import\s*\{([^}]*)\}\s*from\s*[\"']\./([^\"']+)[\"'];?[ \t]*$", re.M
)
EXPORT_DECL_RE = re.compile(
    r"^export\s+((?:async\s+)?(?:function|const|let|class|var))\s+([A-Za-z_$][\w$]*)", re.M
)
TOP_DECL_RE = re.compile(
    r"^(?:export\s+)?((?:async\s+)?(?:function|const|let|class|var))\s+([A-Za-z_$][\w$]*)", re.M
)

# 这些写法一旦出现，说明有人引进了打包器才该有的东西
UNSUPPORTED = (
    ("export default", "不支持 default export，改用具名导出"),
    ("import * as", "不支持命名空间导入，改用具名导入"),
    ('import "', "不支持无绑定 import，请把副作用写进 main.js"),
)


def _exports(src: str) -> set[str]:
    return {m.group(2) for m in EXPORT_DECL_RE.finditer(src)}


def _imports(src: str) -> list[tuple[str, list[str]]]:
    out = []
    for m in IMPORT_RE.finditer(src):
        names = [n.strip() for n in m.group(1).split(",") if n.strip()]
        out.append((m.group(2), names))
    return out


def _check_supported(name: str, src: str) -> None:
    for token, why in UNSUPPORTED:
        if token in src:
            raise SystemExit(f"{name} 用了不支持的写法「{token}」：{why}")


def _strip(src: str) -> str:
    src = IMPORT_RE.sub("", src)
    src = EXPORT_DECL_RE.sub(lambda m: f"{m.group(1)} {m.group(2)}", src)
    return re.sub(r"\n{3,}", "\n\n", src).strip("\n")


def bundle(entry: Path) -> str:
    """从 entry 出发按依赖顺序拼成一个脚本。"""
    entry = Path(entry)
    js_dir = entry.parent
    sources: dict[str, str] = {}
    order: list[str] = []

    def visit(path: Path, stack: tuple[str, ...] = ()) -> None:
        name = path.name
        # 先查栈再查缓存：sources 是「已读完」的集合，循环引用进不去它
        if name in stack:
            raise SystemExit(f"模块循环引用：{' → '.join([*stack, name])}")
        if name in sources:
            return
        if not path.exists():
            raise SystemExit(f"找不到模块：{path}")
        src = path.read_text(encoding="utf-8")
        _check_supported(name, src)
        sources[name] = src
        for dep, names in _imports(src):
            dep_path = js_dir / dep
            if not dep_path.exists():
                raise SystemExit(f"{name} 导入了不存在的模块 {dep}")
            exported = _exports(dep_path.read_text(encoding="utf-8"))
            missing = sorted(n for n in names if n not in exported)
            if missing:
                raise SystemExit(
                    f"{name} 从 {dep} 导入的 {missing} 没有对应导出——多半是改了名但漏改引用"
                )
            visit(dep_path, (*stack, name))
        order.append(name)

    visit(entry)

    owner: dict[str, str] = {}
    for name in order:
        for m in TOP_DECL_RE.finditer(_strip(sources[name])):
            symbol = m.group(2)
            if symbol in owner:
                raise SystemExit(
                    f"顶层名冲突：{symbol} 同时出现在 {owner[symbol]} 和 {name}，"
                    "拼接后会互相覆盖，请改名"
                )
            owner[symbol] = name

    chunks = []
    for name in order:
        body = _strip(sources[name])
        fence = f"/* ── {name} " + "─" * max(4, 60 - len(name)) + " */"
        chunks.append(f"{fence}\n{body}")
    return "\n\n".join(chunks) + "\n"
