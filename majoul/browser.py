"""Edge 驱动创建。

两点值得说明：

1. 牌谱屋的 CAP 校验会检查 ``navigator.webdriver``，Selenium 默认把它设为 true，
   结果是 /cap/.../redeem 返回 403、表格永远停在 loading。这里在文档加载前注入脚本
   把它删掉，页面才认为这是普通浏览器。
2. 每个进程用独立的 ``user-data-dir``。Chromium 对同一配置目录加排他锁，
   多进程共用一个目录会直接启动失败。
"""

from __future__ import annotations

from pathlib import Path

from selenium import webdriver
from selenium.webdriver.edge.options import Options

from .config import browser_profile

STEALTH_JS = "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"


def make_driver(
    profile: str = "default",
    *,
    headless: bool = False,
    window: tuple[int, int] = (1440, 1000),
    eager: bool = True,
) -> webdriver.Edge:
    """创建一个去自动化标记的 Edge 实例。

    Args:
        profile: 配置目录名，同一时刻只能有一个进程使用同一个名字。
        headless: 无头模式。两处站点在无头下更容易触发风控，默认关闭。
        window: 初始窗口尺寸，抓取表格时视口高度会影响滚动步长。
        eager: 用 ``none`` 加载策略，页面不必等资源全部就绪（抓取表格时更快）。
    """
    path: Path = browser_profile(profile)
    path.mkdir(parents=True, exist_ok=True)

    options = Options()
    if eager:
        options.page_load_strategy = "none"
    options.add_argument(f"--window-size={window[0]},{window[1]}")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument(f"--user-data-dir={path}")
    options.add_argument("--log-level=3")
    options.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])
    options.add_experimental_option("useAutomationExtension", False)
    if headless:
        options.add_argument("--headless=new")

    driver = webdriver.Edge(options=options)
    driver.execute_cdp_cmd("Page.addScriptToEvaluateOnNewDocument", {"source": STEALTH_JS})
    if not headless:
        driver.set_window_size(*window)
    return driver


def disable_cache(driver: webdriver.Edge) -> None:
    """关掉浏览器的 HTTP 缓存。

    Chromium 对没有 ``Cache-Control`` 的响应会按 ``Last-Modified`` 猜一个新鲜期，
    而本地 ``http.server`` 正好是这种响应。改完 ``web/js/*.js`` 后直接重开页面，
    模块仍可能整份从磁盘缓存里取——页面上看到的是旧代码，改动静默失效。
    验证脚本一律在 ``get()`` 之前调这个。
    """
    driver.execute_cdp_cmd("Network.enable", {})
    driver.execute_cdp_cmd("Network.setCacheDisabled", {"cacheDisabled": True})


def close_quietly(driver: webdriver.Edge | None) -> None:
    """关浏览器，失败也不抛——收尾阶段不该掩盖真正的异常。"""
    if driver is None:
        return
    try:
        driver.quit()
    except Exception:  # noqa: BLE001
        pass
