"""本地 demo：验证「牌效率」卡上的四个子页签，以及手机上六个导航项。

子页签并进总览之后，原来的「统计」页不再单独存在，所以这里只跑总览：
切页签、看每组条目数、点一个 ? 看浮层，最后在 390px 宽度下确认导航不溢出。
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from majoul.browser import disable_cache, make_driver  # noqa: E402

PORT = 8966
# 页签 → (标签, 条目数)
TABS = {"base": ("基础", 15), "riichi": ("立直", 12), "states": ("和铳", 10), "furo": ("副露后", 3)}


def main() -> int:
    server = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(PORT), "--bind", "127.0.0.1"],
        cwd=str(ROOT / "web"),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(1.5)
    driver = make_driver("demo-stats", headless=True, eager=False, window=(1440, 1200))
    disable_cache(driver)
    try:
        driver.get(f"http://127.0.0.1:{PORT}/")
        deadline = time.time() + 25
        while time.time() < deadline:
            if driver.execute_script("return document.querySelectorAll('.kpi').length"):
                break
            time.sleep(0.5)

        # 0) 导航只剩六项，且没有独立的「统计」视图
        nav = driver.execute_script("return [...document.querySelectorAll('.nav .nav-item')].map(b => b.textContent)")
        print("侧栏导航:", nav)
        if nav != ["总览", "趋势", "段位", "对局", "复盘", "诊断"]:
            print("FAIL 导航项不符合预期")
            return 1
        if driver.execute_script("return !!document.getElementById('view-detail')"):
            print("FAIL 「统计」视图没删干净")
            return 1

        # 1) 四个子页签都在总览的牌效率卡里
        tabs = driver.execute_script(
            "return [...document.querySelectorAll('#statTabs .sub-tab')].map(b => b.textContent)"
        )
        print("子页签:", tabs)
        if tabs != [v[0] for v in TABS.values()]:
            print("FAIL 子页签与预期不符")
            return 1

        # 2) 逐个切页签，条目数要对得上（数字写错说明分组串了）
        for key, (label, count) in TABS.items():
            driver.execute_script(f"document.querySelector(`.sub-tab[data-tab='{key}']`).click()")
            time.sleep(0.4)
            got = driver.execute_script(
                """return {tab: document.querySelector('.sub-tab.is-active')?.textContent,
                           n: document.querySelectorAll('#statPanels .sum-item').length,
                           first: document.querySelector('#statPanels .sum-item b')?.textContent}"""
            )
            print(f"  {label}: {got}")
            if got["tab"] != label or got["n"] != count:
                print(f"FAIL {label} 页签渲染异常")
                return 1

        # 3) 页签内的 ? 可展开
        driver.execute_script("document.querySelector('#statPanels .tip-mark')?.click()")
        time.sleep(0.3)
        tip = driver.execute_script(
            """const m = document.querySelector('#statPanels .tip-mark');
               return m ? {expanded: m.getAttribute('aria-expanded'),
                           shown: [...document.querySelectorAll('#statPanels .tip-body')]
                             .filter(b => getComputedStyle(b).display !== 'none').length} : null"""
        )
        print("页签内 tip:", tip)
        if not tip or tip["expanded"] != "true" or tip["shown"] != 1:
            print("FAIL 页签内的 ? 没能展开，或同时开了多个")
            return 1

        # 4) 时间筛选：19 个预设、单选、随筛选重算；自定开始时间单独验证
        driver.execute_script("document.getElementById('timeTrigger').click()")
        time.sleep(0.3)
        items = driver.execute_script(
            "return [...document.querySelectorAll('#timeMenu .fm-item')].map(b => b.textContent)"
        )
        print(f"时间菜单 {len(items)} 项:", items[:3], "...", items[-2:])
        if len(items) != 19 or "最近 5000 场" not in items:
            print("FAIL 时间菜单项与牌谱屋不一致")
            return 1

        driver.execute_script("document.querySelector(`.sub-tab[data-tab='base']`).click()")
        time.sleep(0.3)
        before = driver.execute_script("return document.querySelector('#statPanels .sum-item b')?.textContent")
        driver.execute_script("document.querySelector('[data-preset=\"n100\"]').click()")
        time.sleep(0.9)
        after = driver.execute_script("return document.querySelector('#statPanels .sum-item b')?.textContent")
        label = driver.execute_script("return document.getElementById('timeLabel').textContent")
        print(f"筛选前 {before} → {label} {after}")
        if before == after or label != "最近 100 场":
            print("FAIL 时间预设没有生效")
            return 1

        driver.execute_script("document.getElementById('timeTrigger').click()")
        time.sleep(0.25)
        driver.execute_script("document.querySelector('[data-custom=\"from\"]').click()")
        time.sleep(0.25)
        driver.execute_script(
            "const i = document.getElementById('dateFrom'); i.value = '2026-01-01';"
            "i.dispatchEvent(new Event('change'))"
        )
        time.sleep(0.9)
        custom = driver.execute_script("return document.getElementById('timeLabel').textContent")
        print("自定开始时间:", custom)
        if custom != "2026-01-01 起":
            print("FAIL 自定开始时间没有生效")
            return 1
        driver.execute_script("document.getElementById('dateClear').click()")
        time.sleep(0.8)
        if driver.execute_script("return document.getElementById('timeLabel').textContent") != "全部":
            print("FAIL 清除自定后没有回到全部")
            return 1

        # 5) 截图落到 build/：这是验证脚本，跑在真实数据上，
        #    写进 docs/images 会把真实统计带进版本库（仓库约定不放真实对局）
        shots = ROOT / "build" / "shots"
        shots.mkdir(parents=True, exist_ok=True)
        driver.execute_script("document.querySelector(`.sub-tab[data-tab='base']`).click()")
        time.sleep(0.4)
        driver.find_element("css selector", "#view-overview .card").screenshot(
            str(shots / "stats-1-base.png")
        )
        driver.execute_script("document.querySelector(`.sub-tab[data-tab='riichi']`).click()")
        time.sleep(0.4)
        driver.find_element("css selector", "#view-overview .card").screenshot(
            str(shots / "stats-2-riichi.png")
        )

        # 5.5) 三个「不多开入口」的检查：对局表直达复盘、月度窄条并进趋势卡、
        #      诊断页不再有统计摘要卡。这三处是最容易被后续改动悄悄改回去的。
        driver.execute_script("document.querySelector(`.nav-item[data-view='games']`).click()")
        time.sleep(1.0)
        link = driver.execute_script(
            """const b = document.querySelector('#gamesTable [data-review]');
               return b ? b.dataset.review : null"""
        )
        if not link:
            print("FAIL 对局表里没有「复盘」入口")
            return 1
        driver.execute_script("document.querySelector('#gamesTable [data-review]').click()")
        time.sleep(1.2)
        jumped = driver.execute_script(
            """return {view: document.querySelector('.view.is-active')?.id,
                       uuid: document.getElementById('decisionGame')?.value,
                       rows: document.querySelectorAll('#decisionList .decision-row').length}"""
        )
        print("对局表 → 复盘:", jumped)
        if jumped["view"] != "view-review" or jumped["uuid"] != link or not jumped["rows"]:
            print("FAIL 点「复盘」没有带着这局落到复盘视图")
            return 1

        driver.execute_script("document.querySelector(`.nav-item[data-view='trend']`).click()")
        time.sleep(1.4)
        trend = driver.execute_script(
            """const strip = document.getElementById('chartMonthVolume');
               return {inCard: !!strip.closest('#view-trend .card'),
                       cards: document.querySelectorAll('#view-trend .card').length,
                       hint: document.getElementById('monthVolumeHint')?.textContent}"""
        )
        print("趋势卡:", trend)
        if not trend["inCard"] or trend["cards"] != 3:
            print("FAIL 月度对局量没有并进趋势卡（或又拆回了独立卡）")
            return 1

        driver.execute_script("document.querySelector(`.nav-item[data-view='diag']`).click()")
        time.sleep(1.2)
        diag = driver.execute_script(
            """return {summary: !!document.getElementById('summary'),
                       cards: document.querySelectorAll('#view-diag .card').length}"""
        )
        print("诊断页:", diag)
        if diag["summary"] or diag["cards"] != 6:
            print("FAIL 诊断页卡片数量异常或仍挂着旧统计摘要卡")
            return 1

        # 6) 手机：六列导航是否可读、页签是否可点
        driver.set_window_size(390, 844)
        driver.get(f"http://127.0.0.1:{PORT}/")
        time.sleep(2.5)
        m = driver.execute_script(
            """const nav = document.querySelector('.mobile-nav');
               const btns = [...nav.querySelectorAll('.nav-item')];
               return {count: btns.length,
                       labels: btns.map(b => b.textContent),
                       overflow: nav.scrollWidth > nav.clientWidth,
                       tabs: document.querySelectorAll('#statTabs .sub-tab').length}"""
        )
        print("手机:", m)
        if m["count"] != 6 or m["overflow"] or m["tabs"] != 4:
            print("FAIL 手机导航或页签异常")
            return 1
        driver.save_screenshot(str(ROOT / "build" / "shots" / "stats-3-mobile.png"))

        sev = [
            e for e in driver.get_log("browser")
            if e.get("level") == "SEVERE" and "127.0.0.1" in e.get("message", "")
        ]
        print("页面自身报错:", len(sev))
        for e in sev[:3]:
            print("  ", e.get("message", "")[:200])
        return 0 if not sev else 1
    finally:
        driver.quit()
        server.terminate()


if __name__ == "__main__":
    raise SystemExit(main())
