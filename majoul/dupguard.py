"""重复定义守卫：同一个文件里出现两遍同名定义 / 同名标题 / 同一段落，一律报错。

为什么需要它：这类重复全部来自「往文件尾追加补丁」，而不是定位替换。
2026-12 连续踩了三次同一个错法——``reports.snake_to_camel`` 定义两遍、
``dataset.build`` 里补 ``danScore`` 的五连行跑两遍、侧栏抽屉与 ``runbook.md``
各多出一整段。人工 review 能抓到一次，抓不到下一次，所以让它变成会红的测试。

不查「HTML 里同名标题」：四麻与三麻的卡片本来就叫同一个名字（「牌效率」
「安定段位」各出现三次），那是设计不是残留。只查「标题 + 紧跟的段落
都一模一样」这种整块复制。

用法：``python -m majoul.dupguard``，有问题以退出码 1 结束。
"""

from __future__ import annotations

import ast
import re
import sys
from dataclasses import dataclass
from pathlib import Path

# 段落要够长才判重：短句（「无改动」「见上」）重复是正常写法
MIN_PARAGRAPH = 40


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    kind: str
    detail: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}  [{self.kind}] {self.detail}"


def _first_line(text: str, needle: str, start: int = 0) -> int:
    """needle 在 text 里第一次出现的行号（1 起），找不到时回退到 1。"""
    idx = text.find(needle, start)
    return text.count("\n", 0, idx) + 1 if idx >= 0 else 1


def _py_dups(path: Path) -> list[Finding]:
    """顶层 def / class 重名。函数体内嵌定义不算——同名闭包是合法写法。"""
    text = path.read_text(encoding="utf-8")
    try:
        tree = ast.parse(text)
    except SyntaxError as exc:  # 语法错由 pytest 与 node --check 管，这里不重复报
        return [Finding(str(path), exc.lineno or 1, "syntax", str(exc.msg))]

    seen: dict[str, int] = {}
    out: list[Finding] = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        name = node.name
        if name in seen:
            out.append(
                Finding(
                    str(path),
                    node.lineno,
                    "py-dup",
                    f"{name} 已在前文第 {seen[name]} 行定义过",
                )
            )
        else:
            seen[name] = node.lineno
    return out


_JS_FN = re.compile(r"^(?:export\s+)?(?:async\s+)?function\s+(\w+)")
_JS_VAR = re.compile(r"^(?:export\s+)?(?:const|let)\s+(\w+)\s*=")


def _js_dups(path: Path) -> list[Finding]:
    """顶层 function / const / let 重名。只认行首，块内的同名变量不误报。"""
    out: list[Finding] = []
    seen: dict[str, int] = {}
    for no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        match = _JS_FN.match(line) or _JS_VAR.match(line)
        if not match:
            continue
        name = match.group(1)
        if name in seen:
            out.append(
                Finding(str(path), no, "js-dup", f"{name} 已在前文第 {seen[name]} 行声明过")
            )
        else:
            seen[name] = no
    return out


_HEADING = re.compile(r"^#{2,3}\s+(.+?)\s*$", re.M)


def _md_dups(path: Path) -> list[Finding]:
    """同名小节标题、以及整段一字不差的段落。"""
    text = path.read_text(encoding="utf-8")
    out: list[Finding] = []

    seen: dict[str, int] = {}
    for match in _HEADING.finditer(text):
        title = match.group(1)
        line = text.count("\n", 0, match.start()) + 1
        if title in seen:
            out.append(
                Finding(str(path), line, "md-heading", f"「{title}」已在前文第 {seen[title]} 行出现过")
            )
        else:
            seen[title] = line

    # 段落：跳过表格、代码块、标题、列表项——它们重复有正当理由
    cursor = 0
    seen_para: dict[str, int] = {}
    for block in re.split(r"\n\s*\n", text):
        line = text.count("\n", 0, cursor) + 1
        cursor += len(block) + 1
        body = block.strip()
        if len(body) < MIN_PARAGRAPH:
            continue
        if body.startswith(("|", "```", "#", "-", "*", ">", "<")):
            continue
        if body in seen_para:
            out.append(
                Finding(
                    str(path),
                    line,
                    "md-paragraph",
                    f"与第 {seen_para[body]} 行的段落一字不差",
                )
            )
        else:
            seen_para[body] = line
    return out


_HTML_BLOCK = re.compile(r"<h([23])[^>]*>(.*?)</h\1>\s*<p[^>]*>(.*?)</p>", re.S)


def _norm(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", html)).strip()


def _html_dups(path: Path) -> list[Finding]:
    """标题 + 紧跟段落整块复制。同名标题但正文不同不报（四麻/三麻共用卡名）。"""
    text = path.read_text(encoding="utf-8")
    seen: dict[tuple[str, str], int] = {}
    out: list[Finding] = []
    for match in _HTML_BLOCK.finditer(text):
        title = _norm(match.group(2))
        body = _norm(match.group(3))
        if not title or not body:
            continue
        key = (title, body)
        line = text.count("\n", 0, match.start()) + 1
        if key in seen:
            out.append(
                Finding(
                    str(path),
                    line,
                    "html-block",
                    f"「{title}」整段与第 {seen[key]} 行重复",
                )
            )
        else:
            seen[key] = line
    return out


def targets(root: Path) -> list[Path]:
    files: list[Path] = []
    for pattern in ("majoul/*.py", "scripts/*.py", "tests/*.py", "web/js/*.js"):
        files.extend(sorted(root.glob(pattern)))
    files.extend(sorted(root.glob("docs/*.md")))
    readme = root / "README.md"
    if readme.exists():
        files.append(readme)
    page = root / "web" / "index.html"
    if page.exists():
        files.append(page)
    return files


def scan_file(path: Path) -> list[Finding]:
    suffix = path.suffix.lower()
    if suffix == ".py":
        return _py_dups(path)
    if suffix == ".js":
        return _js_dups(path)
    if suffix == ".md":
        return _md_dups(path)
    if suffix == ".html":
        return _html_dups(path)
    return []


def scan(root: Path) -> list[Finding]:
    out: list[Finding] = []
    for path in targets(root):
        out.extend(scan_file(path))
    return out


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    findings = scan(root)
    if not findings:
        print(f"OK：{len(targets(root))} 个文件里没有重复定义")
        return 0
    for item in findings:
        print(item)
    print(f"\n{len(findings)} 处重复：多半是往文件尾追加补丁留下的，定位替换掉。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
