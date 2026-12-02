"""ESM 拼包器：它承担 report.html 的内联，出错就是白屏，所以边界要钉死。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from majoul.bundle import bundle


def _mk(tmp_path: Path, name: str, body: str) -> Path:
    path = tmp_path / name
    path.write_text(body, encoding="utf-8")
    return path


def test_bundle_orders_dependencies_first(tmp_path):
    _mk(tmp_path, "a.js", 'export const A = 1;\n')
    _mk(tmp_path, "b.js", 'import { A } from "./a.js";\nexport const B = A + 1;\n')
    entry = _mk(tmp_path, "main.js", 'import { B } from "./b.js";\nconsole.log(B);\n')

    code = bundle(entry)

    assert code.index("const A = 1") < code.index("const B = A + 1")
    assert not re.search(r"^import\s", code, re.M)
    assert not re.search(r"^export\s", code, re.M)


def test_bundle_keeps_each_module_once(tmp_path):
    _mk(tmp_path, "a.js", "export const A = 1;\n")
    _mk(tmp_path, "b.js", 'import { A } from "./a.js";\nexport const B = A;\n')
    _mk(tmp_path, "c.js", 'import { A } from "./a.js";\nexport const C = A;\n')
    entry = _mk(tmp_path, "main.js", 'import { B } from "./b.js";\nimport { C } from "./c.js";\n')

    code = bundle(entry)
    # 共享依赖只应出现一次
    assert code.count("const A = 1") == 1


def test_bundle_rejects_import_of_missing_export(tmp_path):
    """改名后漏改引用 → 运行时会是 undefined，这里必须提前拦住。"""
    _mk(tmp_path, "a.js", "export const A = 1;\n")
    entry = _mk(tmp_path, "main.js", 'import { A, Renamed } from "./a.js";\n')
    with pytest.raises(SystemExit) as exc:
        bundle(entry)
    assert "Renamed" in str(exc.value)


def test_bundle_rejects_duplicate_top_level_names(tmp_path):
    _mk(tmp_path, "a.js", "export const X = 1;\n")
    entry = _mk(tmp_path, "main.js", 'import { X } from "./a.js";\nconst X = 2;\n')
    with pytest.raises(SystemExit) as exc:
        bundle(entry)
    assert "X" in str(exc.value)


def test_bundle_rejects_cycle(tmp_path):
    _mk(tmp_path, "a.js", 'import { B } from "./b.js";\nexport const A = 1;\n')
    _mk(tmp_path, "b.js", 'import { A } from "./a.js";\nexport const B = 2;\n')
    entry = _mk(tmp_path, "main.js", 'import { A } from "./a.js";\n')
    with pytest.raises(SystemExit) as exc:
        bundle(entry)
    assert "循环" in str(exc.value)


@pytest.mark.parametrize(
    "body,why",
    [
        ('export default function f() {}\n', "default"),
        ('import * as ns from "./a.js";\n', "命名空间"),
        ('import "./a.js";\n', "无绑定"),
    ],
)
def test_bundle_rejects_unsupported_syntax(tmp_path, body, why):
    _mk(tmp_path, "a.js", "export const A = 1;\n")
    entry = _mk(tmp_path, "main.js", body)
    with pytest.raises(SystemExit) as exc:
        bundle(entry)
    assert why in str(exc.value)


def test_bundle_rejects_missing_module(tmp_path):
    entry = _mk(tmp_path, "main.js", 'import { A } from "./nope.js";\n')
    with pytest.raises(SystemExit) as exc:
        bundle(entry)
    assert "nope.js" in str(exc.value)


def test_real_frontend_bundles_cleanly():
    """真仓库的入口必须能拼出来——这条是「改了前端忘了哪个引用」的总闸。"""
    web = Path(__file__).resolve().parent.parent / "web"
    code = bundle(web / "js" / "main.js")

    assert "boot();" in code
    assert "window.__DATASET__" in code
    # 模块标记要在，出问题时能一眼看出拼接顺序
    for name in ("core.js", "charts.js", "views.js", "main.js"):
        assert name in code
    # 内联脚本里出现 import/export 会被浏览器当场判语法错误
    assert not re.search(r"^\s*import\s", code, re.M)
    assert not re.search(r"^export\s", code, re.M)
