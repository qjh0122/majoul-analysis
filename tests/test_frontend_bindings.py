"""页面节点绑定必须走 ``on()``，不能直接给 ``getElementById(...)`` 的结果赋值事件属性。

线上真实故障（2026-12-02）：发布后浏览器仍留着上一版 ``index.html``（没有 ``#statTabs``），
而 ``js/main.js`` 已经是新版。旧写法 ``document.getElementById("statTabs").onclick = ...``
在骨架缺节点时抛 ``TypeError: Cannot set properties of null``，``initFilters`` 随之中断，
整页退化成一句「数据集加载失败」——看起来像数据坏了，实际只是 HTML 缓存。

``on()`` 缺节点时只跳过并留一条 console 提示；``boot()`` 另有版本校验，会带 ``?v=`` 重载一次。
这条测试锁住写法，避免下次又直接赋值。
"""

from __future__ import annotations

import re
from pathlib import Path

MAIN = Path(__file__).resolve().parent.parent / "web" / "js" / "main.js"

# 只禁事件属性：读 textContent / value / innerHTML 是正常的，不算绑定
DIRECT_BINDING = re.compile(r'getElementById\("[^"]+"\)\.(onclick|onchange|oninput|onsubmit)\s*=')


def test_no_direct_event_binding_on_get_element_by_id() -> None:
    hits = DIRECT_BINDING.findall(MAIN.read_text(encoding="utf-8"))
    assert not hits, f"改用 on(id, type, handler)：发现 {len(hits)} 处直接赋值 {set(hits)}"


def test_boot_checks_for_stale_page() -> None:
    """版本校验必须挂在启动路径上，否则旧骨架 + 新脚本仍然会静默少一块功能。"""
    src = MAIN.read_text(encoding="utf-8")
    boot = src[src.index("export async function boot()") :]
    assert "pageIsStale()" in boot
    assert "reloadForStalePage()" in boot


def test_required_nodes_cover_the_tabs_and_table() -> None:
    """校验清单至少要覆盖最容易在两次发布之间变化的那几个容器。"""
    src = MAIN.read_text(encoding="utf-8")
    line = next(l for l in src.splitlines() if "REQUIRED_NODES =" in l)
    for node in ("statTabs", "statPanels", "gamesTable", "mobileNav"):
        assert f'"{node}"' in line, f"REQUIRED_NODES 缺少 {node}"


def test_offline_boot_binds_tips() -> None:
    """离线 report.html 走 window.__DATASET__ 分支，进入前必须已绑定 initTips()。"""
    src = MAIN.read_text(encoding="utf-8")
    boot = src[src.index("export async function boot()") :]
    assert boot.index("initTips()") < boot.index("window.__DATASET__")
