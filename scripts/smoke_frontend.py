"""前端迁移后的一次性冒烟：本地起服务，用真实浏览器跑一遍六个视图。

不是长期测试（依赖本机 Edge），只用来确认拆模块没有改变任何页面行为。
"""

import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from majoul.browser import disable_cache, make_driver  # noqa: E402

PORT = 8931
ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    server = subprocess.Popen(
        [sys.executable, "-m", "http.server", str(PORT), "--bind", "127.0.0.1"],
        cwd=str(ROOT / "web"),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    time.sleep(1.5)
    driver = make_driver("smoke-split", headless=True, eager=False)
    disable_cache(driver)
    try:
        driver.get(f"http://127.0.0.1:{PORT}/")
        deadline = time.time() + 25
        while time.time() < deadline:
            n = driver.execute_script("return document.querySelectorAll('.kpi').length")
            if n:
                break
            time.sleep(0.5)
        else:
            err = driver.execute_script(
                "return document.querySelector('#kpiGrid')?.textContent || ''"
            )
            print("FAIL 页面没渲染出 KPI：", err[:300])
            return 1

        kpis = driver.execute_script(
            "return [...document.querySelectorAll('.kpi')].map(k => k.querySelector('.kpi-label').textContent + '=' + k.querySelector('.kpi-value').textContent)"
        )
        print("KPI:", " | ".join(kpis))

        # 视图切换：每个 nav 按钮点一次，确认对应 section 激活且没有抛错
        views = ["overview", "trend", "rank", "games", "review", "diag"]
        for v in views:
            driver.execute_script(
                "document.querySelector(`.nav-item[data-view='%s']`)?.click()" % v
            )
            time.sleep(0.6)
            ok = driver.execute_script(
                "return document.querySelector('#view-%s')?.classList.contains('is-active')"
                % v
            )
            charts = driver.execute_script(
                "return document.querySelectorAll('canvas').length"
            )
            print(f"  视图 {v}: {'OK' if ok else 'FAIL'}  canvas={charts}")
            if not ok:
                return 1

        # 时间筛选：预设是单选，选「最近 100 场」后 KPI 的对局数应变成 100
        def pick_time(preset: str) -> None:
            driver.execute_script("document.getElementById('timeTrigger').click()")
            time.sleep(0.25)
            driver.execute_script(
                f"document.querySelector('[data-preset=\"{preset}\"]').click()"
            )
            time.sleep(0.9)

        # 先量一份全量的安定段位做基准，再逐个加筛选条件
        driver.execute_script(
            "document.querySelector(`.nav-item[data-view='rank']`).click()"
        )
        time.sleep(1.2)
        stable_all = driver.execute_script(
            "return { label: document.querySelector('#stableCard .stable-value')?.textContent || "
            "(document.querySelector('#stableCard .empty')?.textContent || ''),"
            " n: (document.querySelector('#stableCard .stable-grid b')?.textContent || ''),"
            " chartNote: (document.querySelector('#rankPointsNote')?.textContent || '').slice(0, 40) }"
        )
        print(f"  安定段位(全部): {stable_all}")

        driver.execute_script(
            "document.querySelector(`.nav-item[data-view='overview']`).click()"
        )
        before = driver.execute_script(
            "return document.querySelector('.kpi .kpi-value').textContent"
        )
        pick_time("n100")
        after = driver.execute_script(
            "return document.querySelector('.kpi .kpi-value').textContent"
        )
        print(f"  最近100场筛选：{before} → {after}")
        if after.strip() != "100局":
            print("FAIL 「最近 100 场」没有生效")
            return 1

        # 房间是单选：点玉南后，表格里只应该出现玉之间（先清掉时间条件）
        driver.execute_script("document.getElementById('resetBtn').click()")
        time.sleep(0.6)
        driver.execute_script(
            "document.querySelector(`.nav-item[data-view='games']`).click()"
        )
        time.sleep(0.6)
        driver.execute_script(
            'document.querySelector("#roomFilter .chip[data-room=Jade]").click()'
        )
        time.sleep(0.8)
        rooms = driver.execute_script(
            "return [...new Set([...document.querySelectorAll('#gamesTable tbody tr')].map(r => r.children[1].textContent))]"
        )
        print(f"  玉南筛选后的房间：{rooms}")
        if rooms != ["玉之间"]:
            print("FAIL 房间单选没有生效")
            return 1

        # 样本不足的分支：本月大概率只有个位数局
        driver.execute_script(
            "document.querySelector(`.nav-item[data-view='rank']`).click()"
        )
        time.sleep(0.8)
        pick_time("m")
        stable_month = driver.execute_script(
            "return { label: document.querySelector('#stableCard .stable-value')?.textContent || '',"
            " empty: document.querySelector('#stableCard .empty')?.textContent || '' }"
        )
        print(f"  安定段位(本月): {stable_month}")

        # 样本足够的分支：玉南 + 最近 100 场（若该房间本身 ≤100 局，则用中位日期截出子集）
        pick_time("n100")
        time.sleep(1.2)
        read_stable = (
            "return { label: document.querySelector('#stableCard .stable-value')?.textContent || '',"
            " empty: document.querySelector('#stableCard .empty')?.textContent || '',"
            " n: (document.querySelector('#stableCard .stable-grid b')?.textContent || ''),"
            " note: (document.querySelector('#rankPointsNote')?.textContent || '').slice(0, 22) }"
        )
        stable_window = driver.execute_script(read_stable)
        if stable_window["n"] == stable_all["n"]:
            # 该房间不足 100 局，改用自定起始日期裁掉早半段，确保真能测到筛选重算
            driver.execute_script(
                "document.querySelector('#timeTrigger').click();"
                "document.querySelector('[data-custom=\"from\"]').click();"
                "const d = document.querySelector('#dateFrom');"
                "const today = new Date(); today.setDate(today.getDate() - 3);"
                "d.value = today.toISOString().slice(0, 10);"
                "d.dispatchEvent(new Event('change'));"
            )
            time.sleep(1.2)
            stable_window = driver.execute_script(read_stable)
        print(f"  安定段位(玉南子集): {stable_window}")
        if stable_window["n"] == stable_all["n"]:
            print("FAIL 筛选条件没有裁出子集，安定段位测试空转")
            return 1
        if not stable_window["label"] and not stable_window["empty"]:
            print("FAIL 安定段位既无段位也无空态说明")
            return 1
        if (
            stable_window["note"]
            != stable_all["chartNote"][: len(stable_window["note"])]
        ):
            print(
                f"FAIL 段位走势应固定用全量（全量: {stable_all['chartNote']}，筛选后: {stable_window['note']}）"
            )
            return 1

        # 切诊断页前重置筛选，避免上面的窄时间窗把巡目图样本裁空
        driver.execute_script("document.querySelector('#resetBtn').click()")
        time.sleep(0.8)

        # 巡目图：诊断页里新增的一张，依赖 dataset 的 games[].junme
        driver.execute_script(
            "document.querySelector(`.nav-item[data-view='diag']`).click()"
        )
        time.sleep(1.0)
        junme = driver.execute_script(
            "return { hint: document.querySelector('#junmeHint')?.textContent || '',"
            " canvas: document.querySelectorAll('#chartJunme canvas').length,"
            " note: (document.querySelector('#junmeNote')?.textContent || '').slice(0, 120) }"
        )
        print(f"  巡目图: canvas={junme['canvas']}  {junme['hint']}")
        print(f"    note: {junme['note']}")
        if not junme["canvas"] or "巡" not in junme["hint"]:
            print("FAIL 巡目图没有渲染")
            return 1

        # 数据集切换器：只有 web/data/index.json 存在且 ≥2 份时才出现
        picker = driver.execute_script(
            "return { hidden: document.querySelector('#datasetPicker')?.hidden,"
            " options: [...document.querySelectorAll('#datasetSelect option')].map(o => o.textContent) }"
        )
        print(f"  数据集切换器: hidden={picker['hidden']}  {picker['options']}")
        if not picker["hidden"]:
            # 不按下标取「最后一项」：默认打开的是 dataset.json（primary），
            # 索引又按最近对局排序，最后一项很可能就是当前这份，切了等于没切
            before = driver.execute_script(
                "const s = document.querySelector('#datasetSelect');"
                "return { value: s.value, kpi: document.querySelector('.kpi .kpi-value')?.textContent }"
            )
            driver.execute_script(
                "const s = document.querySelector('#datasetSelect');"
                "const other = [...s.options].find(o => o.value !== s.value);"
                "if (other) { s.value = other.value; s.dispatchEvent(new Event('change')); }"
            )
            time.sleep(2.0)
            after_switch = driver.execute_script(
                "return { kpi: document.querySelector('.kpi .kpi-value')?.textContent,"
                " brand: document.querySelector('#brandSub')?.textContent,"
                " value: document.querySelector('#datasetSelect').value }"
            )
            print(f"  切换后: {before['kpi']} → {after_switch}")
            if (
                after_switch["value"] == before["value"]
                or after_switch["kpi"] == before["kpi"]
            ):
                print("FAIL 切换数据集没有生效")
                return 1
            # 切回原数据集，避免影响后续断言
            driver.execute_script(
                "const s = document.querySelector('#datasetSelect');"
                f"s.value = {before['value']!r}; s.dispatchEvent(new Event('change'))"
            )
            time.sleep(2.0)

        # 移动端真机视口验证：iPhone 17 Pro Max (440×956, 3x DPR, 灵动岛 59px / 底部 34px) + 紧凑机型 375×812
        mobile_profiles = [
            ("iPhone 17 Pro Max (440x956 + 灵动岛)", 440, 956, 3, 59, 34),
            ("紧凑手机 (375x812)", 375, 812, 2, 0, 0),
        ]
        for label, mw, mh, dpr, sat, sab in mobile_profiles:
            driver.execute_cdp_cmd(
                "Emulation.setDeviceMetricsOverride",
                {"width": mw, "height": mh, "deviceScaleFactor": dpr, "mobile": True},
            )
            driver.execute_cdp_cmd(
                "Emulation.setTouchEmulationEnabled", {"enabled": True}
            )
            driver.execute_script(
                "document.documentElement.style.setProperty('--sat', arguments[0] + 'px');"
                "document.documentElement.style.setProperty('--sab', arguments[1] + 'px');"
                "window.dispatchEvent(new Event('resize'));",
                sat,
                sab,
            )
            time.sleep(0.5)
            for v in views:
                driver.execute_script(
                    f"document.querySelector('#mobileNav .nav-item[data-view=\"{v}\"]')?.click()"
                )
                time.sleep(0.55)
                if v == "review":
                    # 额外巡检盲测模式
                    driver.execute_script(
                        "document.querySelector('#reviewTabs [data-rmode=\"quiz\"]')?.click()"
                    )
                    time.sleep(0.35)
                metrics = driver.execute_script(
                    "return {"
                    "  sw: document.documentElement.scrollWidth,"
                    "  cw: document.documentElement.clientWidth,"
                    "  navBlur: getComputedStyle(document.getElementById('mobileHeader')).backdropFilter || "
                    "           getComputedStyle(document.getElementById('mobileHeader')).webkitBackdropFilter || ''"
                    "}"
                )
                if metrics["sw"] > metrics["cw"] + 1:
                    offenders = driver.execute_script(
                        "const cw = document.documentElement.clientWidth;"
                        "return [...document.querySelectorAll('body *')]"
                        ".map(el => ({ tag: el.tagName, id: el.id, cls: String(el.className || '').slice(0, 40), r: Math.round(el.getBoundingClientRect().right) }))"
                        ".filter(x => x.r > cw + 1).slice(0, 6);"
                    )
                    print(
                        f"FAIL {label} 视图 {v} 发生横向溢出: scrollWidth={metrics['sw']} > clientWidth={metrics['cw']} offenders={offenders}"
                    )
                    return 1
                if "blur" not in metrics["navBlur"]:
                    print(
                        f"FAIL {label} 吸顶导航缺少磨砂玻璃 blur: {metrics['navBlur']!r}"
                    )
                    return 1
                if v == "review":
                    driver.execute_script(
                        "document.querySelector('#reviewTabs [data-rmode=\"global\"]')?.click()"
                    )
                    time.sleep(0.25)

            # 灵动岛吸顶与抽屉安全区核验（仅 iPhone 17 Pro Max 带 59px 灵动岛时）
            if sat > 0:
                driver.execute_script(
                    "document.querySelector('#mobileNav .nav-item[data-view=\"overview\"]')?.click()"
                )
                time.sleep(0.4)
                driver.execute_script("window.scrollTo(0, 420)")
                time.sleep(0.25)
                nav_top = driver.execute_script(
                    "return document.getElementById('mobileBar').getBoundingClientRect().top"
                )
                if nav_top < sat - 1:
                    print(
                        f"FAIL {label} 滚动吸顶后顶栏被灵动岛遮挡: top={nav_top} < sat={sat}"
                    )
                    return 1
                driver.execute_script("window.scrollTo(0, 0)")
                time.sleep(0.2)
                # 展开筛选栏 & 时间 Bottom Sheet 检查无溢出
                driver.execute_script(
                    "document.getElementById('mobileFilterToggle').click()"
                )
                time.sleep(0.25)
                driver.execute_script("document.getElementById('timeTrigger').click()")
                time.sleep(0.3)
                sheet = driver.execute_script(
                    "const r = document.getElementById('timeMenu').getBoundingClientRect();"
                    "return { left: r.left, right: r.right, bottom: r.bottom, vw: window.innerWidth, vh: window.innerHeight };"
                )
                if (
                    sheet["right"] > sheet["vw"] + 1
                    or sheet["bottom"] > sheet["vh"] + 2
                ):
                    print(f"FAIL {label} 时间筛选 Bottom Sheet 溢出视口: {sheet}")
                    return 1
                driver.execute_script(
                    "document.getElementById('timeMenu').hidePopover?.(); document.getElementById('mobileFilterToggle').click();"
                )
                time.sleep(0.2)
                # 抽屉顶部不被灵动岛遮挡
                driver.execute_script(
                    "document.getElementById('methodBtnMobile').click()"
                )
                time.sleep(0.3)
                drawer_title_top = driver.execute_script(
                    "return document.getElementById('drawerTitle').getBoundingClientRect().top"
                )
                if drawer_title_top < sat - 1:
                    print(
                        f"FAIL {label} 口径抽屉标题被灵动岛遮挡: top={drawer_title_top} < sat={sat}"
                    )
                    return 1
                driver.execute_script("document.getElementById('drawerClose').click()")
                time.sleep(0.2)
                # 三麻移动端导航只允许露出「总览 / 段位」2 个 Tab（防止 pointer:coarse 覆盖 [hidden]）
                has_3p = driver.execute_script(
                    "const sw = document.getElementById('variantSwitchMobile'); return Boolean(sw && !sw.hidden);"
                )
                if has_3p:
                    driver.execute_script(
                        "document.querySelector('#variantSwitchMobile [data-variant=\"3p\"]')?.click()"
                    )
                    time.sleep(0.6)
                    visible_tabs = driver.execute_script(
                        "return [...document.querySelectorAll('#mobileNav .nav-item')]"
                        ".filter(el => getComputedStyle(el).display !== 'none')"
                        ".map(el => el.dataset.view);"
                    )
                    if visible_tabs != ["overview", "rank"]:
                        print(
                            f"FAIL {label} 三麻移动端导航露出了无效 Tab: {visible_tabs}"
                        )
                        return 1
                    driver.execute_script(
                        "document.querySelector('#variantSwitchMobile [data-variant=\"4p\"]')?.click()"
                    )
                    time.sleep(0.6)
            print(f"  移动端 {label}: 6 视图零溢出 + 磨砂导航 + 安全区校验 OK")

        driver.execute_cdp_cmd("Emulation.clearDeviceMetricsOverride", {})
        driver.execute_cdp_cmd("Emulation.setTouchEmulationEnabled", {"enabled": False})

        log = driver.get_log("browser") if hasattr(driver, "get_log") else []
        # 只看本页面的错误：Edge 会往控制台灌新标签页和 MSN 组件的策略告警
        origin = f"127.0.0.1:{PORT}"
        severe = [
            e
            for e in log
            if e.get("level") == "SEVERE"
            and origin in e.get("message", "")
            and "favicon"
            not in e.get("message", "")  # 页面本就没有 favicon，404 属预期
        ]
        if severe:
            print("FAIL 控制台报错：")
            for e in severe[:5]:
                print("  ", e.get("message", "")[:300])
            return 1
        print("OK 六个视图全部渲染，无控制台错误")
        return 0
    finally:
        driver.quit()
        server.terminate()


if __name__ == "__main__":
    sys.exit(main())
