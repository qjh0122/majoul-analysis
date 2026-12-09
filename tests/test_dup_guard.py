"""重复定义守卫：既要真的抓到，也不能把设计上的同名当残留。"""

from __future__ import annotations

from pathlib import Path

from majoul.dupguard import scan, scan_file

ROOT = Path(__file__).resolve().parent.parent


def _mk(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


def test_repo_has_no_duplicate_definitions():
    findings = scan(ROOT)
    assert not findings, "\n".join(str(f) for f in findings)


def test_catches_duplicate_python_definition(tmp_path):
    path = _mk(
        tmp_path,
        "mod.py",
        "def camel(name):\n"
        "    return name\n"
        "\n"
        "\n"
        "def camel(name):\n"
        "    return name\n",
    )
    kinds = [f.kind for f in scan_file(path)]
    assert kinds == ["py-dup"]


def test_ignores_nested_definition_with_same_name(tmp_path):
    path = _mk(
        tmp_path,
        "mod.py",
        "def outer():\n"
        "    def helper():\n"
        "        return 1\n"
        "    return helper()\n"
        "\n"
        "\n"
        "def helper():\n"
        "    return 2\n",
    )
    assert scan_file(path) == []


def test_catches_duplicate_js_declaration(tmp_path):
    path = _mk(
        tmp_path,
        "view.js",
        "export const TAB = 'three';\n"
        "\n"
        "function render() {\n"
        "  const inner = 1;\n"
        "  return inner;\n"
        "}\n"
        "\n"
        "function render() {\n"
        "  return 2;\n"
        "}\n",
    )
    findings = scan_file(path)
    assert [f.kind for f in findings] == ["js-dup"]
    assert "render" in findings[0].detail


def test_catches_duplicate_markdown_section(tmp_path):
    path = _mk(
        tmp_path,
        "doc.md",
        "## 八、分级\n"
        "\n"
        "正文。\n"
        "\n"
        "## 八、分级\n"
        "\n"
        "正文。\n",
    )
    assert [f.kind for f in scan_file(path)] == ["md-heading"]


def test_catches_duplicate_markdown_paragraph(tmp_path):
    body = "描述里的「N/4 维度显著」用 BH 校正后的 q 值计数，回答哪几个维度单独成立。"
    path = _mk(tmp_path, "doc.md", f"{body}\n\n{body}\n")
    assert [f.kind for f in scan_file(path)] == ["md-paragraph"]


def test_allows_repeated_short_paragraph(tmp_path):
    path = _mk(tmp_path, "doc.md", "无改动。\n\n无改动。\n")
    assert scan_file(path) == []


def test_catches_duplicated_html_block(tmp_path):
    block = "<h3>三麻</h3>\n<p>三麻是另一套数据集，段位与四麻互相独立，不能混算。</p>"
    path = _mk(tmp_path, "index.html", f"<div>\n{block}\n{block}\n</div>\n")
    assert [f.kind for f in scan_file(path)] == ["html-block"]


def test_allows_same_heading_with_different_body(tmp_path):
    path = _mk(
        tmp_path,
        "index.html",
        "<h3>牌效率</h3>\n<p>四麻的口径。</p>\n<h3>牌效率</h3>\n<p>三麻的口径，来自聚合接口。</p>\n",
    )
    assert scan_file(path) == []
