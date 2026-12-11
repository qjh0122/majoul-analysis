"""界面截图新鲜度守卫：改了前端代码就必须同步重拍合成数据截图。

与 test_privacy_guard / test_dup_guard 同级，跑在 pytest 与本地 pre-commit 中：
通过比对 web/index.html、web/styles.css、web/js/*.js 的 LF 归一化 SHA256 与
docs/images/.manifest.json，无需起浏览器即可在 10ms 内判定截图是否过期。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS_IMAGES = ROOT / "docs" / "images"
MANIFEST = DOCS_IMAGES / ".manifest.json"


def _compute_ui_hash() -> str:
    web = ROOT / "web"
    files = sorted(
        [web / "index.html", web / "styles.css", *(web / "js").glob("*.js")],
        key=lambda p: p.relative_to(ROOT).as_posix(),
    )
    h = hashlib.sha256()
    for path in files:
        rel = path.relative_to(ROOT).as_posix()
        data = path.read_text(encoding="utf-8").replace("\r\n", "\n").encode("utf-8")
        h.update(rel.encode("utf-8") + b"\0" + data + b"\0")
    return h.hexdigest()


def test_docs_screenshots_are_up_to_date() -> None:
    assert MANIFEST.exists(), (
        "缺少 docs/images/.manifest.json，请运行：.venv/Scripts/python scripts/update_screenshots.py"
    )
    data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    expected = _compute_ui_hash()
    assert data.get("uiHash") == expected, (
        "前端代码已更新但 docs/images/ 截图未同步重拍。\n"
        "请运行：.venv/Scripts/python scripts/update_screenshots.py"
    )
    missing = [name for name in data.get("images") or [] if not (DOCS_IMAGES / name).exists()]
    assert not missing, f"docs/images/ 缺少清单中的截图：{missing}"
