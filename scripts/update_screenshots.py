"""用 240 局合成数据重拍 docs/images/ 下的全部界面截图，并写入前端源码指纹。

仓库严禁放真实对局，截图也必须只用合成数据（示例玩家）。
跑完后生成的 docs/images/.manifest.json 供 tests/test_screenshots_fresh.py 校验：
只要改过 web/index.html、web/styles.css 或 web/js/*.js 却没重拍截图，测试与
pre-commit 钩子就会直接拦截。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from majoul import dataset, datasets, sample  # noqa: E402
from majoul.browser import close_quietly, disable_cache, make_driver  # noqa: E402
from majoul.config import Settings  # noqa: E402

DOCS_IMAGES = ROOT / "docs" / "images"
MANIFEST = DOCS_IMAGES / ".manifest.json"
PORT = 8979


def ui_sources() -> list[Path]:
    """决定界面呈现的全部前端源文件（排序固定，保证跨平台哈希一致）。"""
    web = ROOT / "web"
    return sorted(
        [web / "index.html", web / "styles.css", *(web / "js").glob("*.js")],
        key=lambda p: p.relative_to(ROOT).as_posix(),
    )


def compute_ui_hash() -> str:
    """对前端源文件做 LF 归一化后计算 SHA256，保证 Windows 与 Linux CI 一致。"""
    h = hashlib.sha256()
    for path in ui_sources():
        rel = path.relative_to(ROOT).as_posix()
        data = path.read_text(encoding="utf-8").replace("\r\n", "\n").encode("utf-8")
        h.update(rel.encode("utf-8") + b"\0" + data + b"\0")
    return h.hexdigest()


def _prepare_sample_web() -> Path:
    build_sample = ROOT / "build" / "readme-sample"
    build_web = ROOT / "build" / "readme-web"
    if build_sample.exists():
        shutil.rmtree(build_sample)
    if build_web.exists():
        shutil.rmtree(build_web)

    sample.main(["--out", str(build_sample), "--games", "240"])

    # 只拷贝前端静态源码与 vendor，绝不带入真实 web/data/dataset*.json
    for item in ("index.html", "styles.css", "js", "vendor"):
        src = ROOT / "web" / item
        dst = build_web / item
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)

    baseline = ROOT / "web" / "data" / "baseline.json"
    if baseline.exists():
        (build_web / "data").mkdir(parents=True, exist_ok=True)
        shutil.copy2(baseline, build_web / "data" / "baseline.json")

    settings = Settings.load(
        data_dir=build_sample, player_name="示例玩家", player_id=None
    )
    # Settings.load 在 player_id=None 时仍可能从 .env 读主号 ID，这里显式清空
    from dataclasses import replace

    settings = replace(settings, player_id=None, player_name="示例玩家")
    dataset.run(settings, out=build_web / "data" / "dataset.json", print_check=False)
    datasets.write(build_web)
    return build_web


def _wait_ready(driver, timeout: float = 25.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if driver.execute_script("return document.querySelectorAll('.kpi').length"):
            return
        time.sleep(0.3)
    raise SystemExit("等待合成数据页面渲染超时")


def _click_view(driver, view: str, wait: float = 1.0) -> None:
    driver.execute_script(
        f"document.querySelector(`.nav-item[data-view='{view}']`).click()"
    )
    time.sleep(wait)


def _snap_active(driver, out: Path) -> None:
    el = driver.find_element("css selector", ".view.is-active")
    # 动态撑高窗口以完整截取高视图，避免 headless 下截断底部
    h = int(
        driver.execute_script(
            "return Math.max(900, document.documentElement.scrollHeight + 80)"
        )
    )
    driver.set_window_size(1280, min(h, 2400))
    time.sleep(0.4)
    el.screenshot(str(out))


def main() -> int:
    DOCS_IMAGES.mkdir(parents=True, exist_ok=True)
    web_dir = _prepare_sample_web()

    server = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(PORT), "--bind", "127.0.0.1"],
        cwd=str(web_dir),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(1.2)
    driver = make_driver(
        "readme-shots", headless=True, eager=False, window=(1280, 1200)
    )
    disable_cache(driver)
    captured: list[str] = []
    try:
        driver.get(f"http://127.0.0.1:{PORT}/")
        _wait_ready(driver)
        time.sleep(1.0)

        # 1) 总览
        _snap_active(driver, DOCS_IMAGES / "report-overview.png")
        captured.append("report-overview.png")

        # 2) 时间筛选菜单展开
        driver.set_window_size(1280, 900)
        driver.execute_script(
            "window.scrollTo(0, 0); document.getElementById('timeTrigger').click()"
        )
        time.sleep(0.4)
        driver.find_element("css selector", "#timeMenu").screenshot(
            str(DOCS_IMAGES / "filter-time.png")
        )
        captured.append("filter-time.png")
        driver.execute_script("document.getElementById('timeTrigger').click()")
        time.sleep(0.3)

        # 3) 趋势
        _click_view(driver, "trend", 1.2)
        _snap_active(driver, DOCS_IMAGES / "report-trend.png")
        captured.append("report-trend.png")

        # 4) 段位 & 段位分走势卡
        _click_view(driver, "rank", 1.2)
        driver.set_window_size(1280, 1000)
        time.sleep(0.4)
        rank_card = driver.find_element("css selector", "#view-rank .card")
        rank_card.screenshot(str(DOCS_IMAGES / "report-rank.png"))
        rank_card.screenshot(str(DOCS_IMAGES / "rank-demotion.png"))
        captured.extend(["report-rank.png", "rank-demotion.png"])

        # 5) 复盘
        _click_view(driver, "review", 1.0)
        _snap_active(driver, DOCS_IMAGES / "report-review.png")
        captured.append("report-review.png")

        # 6) 诊断
        _click_view(driver, "diag", 1.2)
        _snap_active(driver, DOCS_IMAGES / "report-diag.png")
        captured.append("report-diag.png")

        # 7) 小样本态（选四位 + 最近 4 周或本月）
        _click_view(driver, "overview", 0.6)
        driver.set_window_size(1280, 900)
        driver.execute_script(
            "const s = document.getElementById('rankFilter'); s.value = '4'; s.dispatchEvent(new Event('change'));"
            "document.getElementById('timeTrigger').click();"
        )
        time.sleep(0.25)
        driver.execute_script("document.querySelector('[data-preset=\"w4\"]').click()")
        time.sleep(0.8)
        driver.save_screenshot(str(DOCS_IMAGES / "small-sample.png"))
        captured.append("small-sample.png")

        # 8) 手机端总览（iPhone 17 Pro Max 逻辑视口 440×956，含灵动岛 59px 与底部安全区 34px）
        driver.execute_script("document.getElementById('resetBtn').click()")
        time.sleep(0.5)
        driver.execute_cdp_cmd(
            "Emulation.setDeviceMetricsOverride",
            {"width": 440, "height": 956, "deviceScaleFactor": 2, "mobile": True},
        )
        driver.execute_cdp_cmd("Emulation.setTouchEmulationEnabled", {"enabled": True})
        driver.execute_script(
            "document.documentElement.style.setProperty('--sat', '59px');"
            "document.documentElement.style.setProperty('--sab', '34px');"
            "window.scrollTo(0, 0); window.dispatchEvent(new Event('resize'));"
        )
        time.sleep(0.8)
        driver.save_screenshot(str(DOCS_IMAGES / "report-mobile.png"))
        captured.append("report-mobile.png")
        driver.execute_cdp_cmd("Emulation.clearDeviceMetricsOverride", {})
        driver.execute_cdp_cmd("Emulation.setTouchEmulationEnabled", {"enabled": False})
    finally:
        close_quietly(driver)
        server.terminate()

    manifest = {
        "uiHash": compute_ui_hash(),
        "sources": [p.relative_to(ROOT).as_posix() for p in ui_sources()],
        "images": sorted(captured),
    }
    MANIFEST.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"已更新 {len(captured)} 张合成数据截图，uiHash={manifest['uiHash'][:12]} → {MANIFEST}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
