"""牌谱屋（amae-koromo）牌谱清单抓取。

站点是 React + react-virtualized 的虚拟表格：数据通过需要 CAP 令牌的接口拉取，
接口本身没有公开文档且已多次漂移，因此这里不去碰接口，只让浏览器正常完成校验，
再读取已渲染的行。做法与人工翻页等价——滚动、等待、把看得到的行解析出来。

由此带来两个固有限制，写在这里免得以后误判为 bug：

* 只收录金之间及以上的对局（站点侧限制），银之间打多少都抓不到；
* 虚拟表格只渲染视口附近的行，滚太快会漏。函数会多轮扫描并在
  行数对不上时继续，但仍可能出现个位数缺口，重跑一次通常补齐。
"""

from __future__ import annotations

import csv
import os
import re
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Iterable
from urllib.parse import parse_qs, urlparse

from selenium import webdriver
from selenium.webdriver.common.by import By

from .browser import close_quietly, make_driver
from .config import Settings

PLAYER_URL = "https://amae-koromo.sapk.ch/player/{player_id}/{mode}"
# 三麻在姊妹站点：主站会把 21–26 这些模式码重定向到四麻，必须换域名才看得到三麻列表
THREE_PLAYER_URL = "https://ikeda.sapk.ch/player/{player_id}/{mode}"

# 模式码 → 人数版本。牌谱屋南场四麻 9/12/16、三麻 22/24/26；东场是 8/11/15 与 21/23/25。
THREE_MODES = frozenset({"21", "22", "23", "24", "25", "26"})


def variant_of_mode(mode: str) -> str:
    return "3p" if str(mode) in THREE_MODES else "4p"


def player_url(mode: str, player_id: int) -> str:
    template = THREE_PLAYER_URL if variant_of_mode(mode) == "3p" else PLAYER_URL
    return template.format(player_id=player_id, mode=mode)

# 站点用缩写表示房间，映射到完整名，报表层再翻成中文
ROOM_NAMES = {
    "Thr": "Throne",
    "Jad": "Jade",
    "Gld": "Gold",
    "Thr E": "Throne East",
    "Gld E": "Gold East",
    "Jad E": "Jade East",
}

FIELDS = ["uuid", "paipu_url", "start_time", "score", "rank", "room", "dan", "opp_dan"]

# 段位代码 → 序数基准。牌谱屋实际用的是 Cl 雀士 / Ex 雀杰 / Ms 雀豪 / St 雀圣，
# 后跟 1–3 的星级（雀豪不是 Ma，这里以实测代码为准，不按拼音猜）。
# 序数只用于把「同桌有多强」折算成可比较的数，不对外显示。
DAN_BASE = {"Cl": 1, "Ex": 4, "Ms": 7, "St": 10}
_DAN_RE = re.compile(r"\[([A-Za-z]{2})(\d)\]")


def dan_rank(code: str) -> int | None:
    """``St1`` → 10，``Ma3`` → 9。认不出的写法返回 None，不猜。"""
    m = _DAN_RE.fullmatch(f"[{code}]") if code else None
    if not m or m.group(1) not in DAN_BASE:
        return None
    return DAN_BASE[m.group(1)] + int(m.group(2)) - 1

# 一屏的行数不固定，用行高估算总行数，作为“是否扫完”的参考
_ROW_HEIGHT = 70

_RENDER_ROWS_JS = """
return [...document.querySelectorAll('.ReactVirtualized__Table__row')].map(row => {
  const cells = [...row.querySelectorAll(':scope > [role="gridcell"]')];
  const players = [...row.querySelectorAll('a[title="View game"]')].map(a => ({
    text: (a.textContent || '').trim(),
    href: a.href,
    isTarget: Boolean(a.parentElement && a.parentElement.querySelector('a[title="AI review"]'))
  }));
  return {
    room: (cells[0] ? cells[0].textContent : '').trim(),
    rank: (cells[1] ? cells[1].textContent : '').trim(),
    // 第 3 列是四家合并的一整段文字：[段位] 昵称 [点数] ×4，段位只能从这里拿
    line: (cells[2] ? cells[2].textContent : '').trim(),
    date: (cells[3] ? cells[3].textContent : '').trim(),
    players
  };
});
"""

_TABLE_HEIGHT_JS = """
const tables = [...document.querySelectorAll('.ReactVirtualized__Grid__innerScrollContainer')];
return tables.reduce((max, el) => Math.max(max, el.scrollHeight), 0);
"""


class CrawlError(RuntimeError):
    """抓取过程中的可预期失败（超时、页面结构变化等）。"""


def wait_for_table(driver: webdriver.Edge, timeout: int) -> None:
    """等到表格出现可解析的行；超时给出页面文字，便于判断是验证还是结构变化。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        rows = driver.find_elements(By.CSS_SELECTOR, ".ReactVirtualized__Table__row")
        links = driver.find_elements(By.CSS_SELECTOR, 'a[title="View game"]')
        if rows and links:
            return
        time.sleep(2)

    body = driver.find_element(By.TAG_NAME, "body").text
    raise CrawlError(
        "等待牌谱列表超时。常见原因：CAP 校验未通过（浏览器窗口被遮挡或风控）、"
        "该模式没有对局、站点结构变化。\n页面末尾文字：\n" + body[-600:]
    )


def parse_row(raw: dict, player: str) -> dict | None:
    """把一行渲染结果转成记录；找不到目标玩家就返回 None。

    目标玩家的定位以站点标记为准（该行里同时有 AI review 链接的玩家），
    昵称只作兜底——账号改过名，旧对局仍是同一账号。
    """
    target = next((p for p in raw.get("players", []) if p.get("isTarget")), None)
    if target is None:
        target = next((p for p in raw.get("players", []) if player and player in p.get("text", "")), None)
    if target is None:
        return None

    paipu = (parse_qs(urlparse(target["href"]).query).get("paipu") or [""])[0]
    if not paipu:
        return None

    # 链接形如 ...?paipu=<uuid>_a<actor_id>，后半段是对局内座位号，不是账号 ID
    uuid = paipu.split("_a", 1)[0]

    score_match = re.search(r"\[(-?\d+)\]\s*$", target["text"])
    rank_match = re.search(r"[1-4]", unicodedata.normalize("NFKC", raw.get("rank", "")))
    if not score_match or not rank_match:
        return None
    score = int(score_match.group(1))
    rank = int(rank_match.group(0))

    try:
        start = datetime.strptime(raw.get("date", "").strip(), "%Y/%m/%d %H:%M")
    except ValueError:
        return None

    room = raw.get("room", "").strip()

    # 段位：第 3 列把四家并成一段文字，只能按出现顺序取。
    # 出现顺序与 players 数组一致，所以本人是第「target 在 players 里的下标」个。
    tags = [f"{m.group(1)}{m.group(2)}" for m in _DAN_RE.finditer(raw.get("line") or "")]
    own_index = next((i for i, p in enumerate(raw.get("players", [])) if p is target), -1)

    # 段位与玩家靠下标对齐，两家数量不一致就宁可不填：标错段位比留空更糟
    own_dan = ""
    others: list[int] = []
    if len(tags) == len(raw.get("players") or []) and own_index >= 0:
        own_dan = tags[own_index]
        others = [v for i, t in enumerate(tags) if i != own_index and (v := dan_rank(t)) is not None]
    opp_dan = round(sum(others) / len(others), 2) if others else ""

    return {
        "uuid": uuid,
        "paipu_url": target["href"],
        "start_time": start.strftime("%Y-%m-%d %H:%M:%S"),
        "score": score,
        "rank": rank,
        "room": ROOM_NAMES.get(room, room),
        "dan": own_dan,
        "opp_dan": opp_dan,
    }


def _expected_rows(driver: webdriver.Edge) -> int:
    try:
        height = int(driver.execute_script(_TABLE_HEIGHT_JS) or 0)
    except Exception:  # noqa: BLE001
        return 0
    return round(height / _ROW_HEIGHT) if height else 0


def _collect_pass(driver: webdriver.Edge, player: str, start_y: int = 0) -> dict[str, dict]:
    """从 start_y 扫到页底，边滚边解析。"""
    found: dict[str, dict] = {}
    page_height = int(driver.execute_script("return document.documentElement.scrollHeight"))
    viewport = int(driver.execute_script("return window.innerHeight"))
    step = max(350, int(viewport * 0.7))

    y = start_y
    while y <= page_height:
        driver.execute_script("window.scrollTo(0, arguments[0])", y)
        time.sleep(0.12)
        for raw in driver.execute_script(_RENDER_ROWS_JS):
            try:
                item = parse_row(raw, player)
            except (KeyError, ValueError):
                continue
            if item:
                found[item["uuid"]] = item
        y += step

    driver.execute_script("window.scrollTo(0, document.documentElement.scrollHeight)")
    time.sleep(1.5)
    return found


def scrape_mode(driver: webdriver.Edge, settings: Settings, mode: str, timeout: int) -> dict[str, dict]:
    """抓一个模式的全部对局。模式码决定用主站还是三麻站。"""
    url = player_url(mode, settings.require_player())
    label = f"{mode}"
    print(f"\n打开 {label}：{url}", flush=True)
    driver.get(url)
    wait_for_table(driver, timeout)

    records: dict[str, dict] = {}
    last_height = -1
    stagnant = 0

    # 最多 6 轮：虚拟列表在滚动中会不断追加新行，一轮扫不干净是常态
    for attempt in range(1, 7):
        records.update(_collect_pass(driver, settings.player_name))
        expected = _expected_rows(driver)
        oldest = min((r["start_time"] for r in records.values()), default="-")
        print(
            f"  第 {attempt} 轮：{len(records)} 场 / 页面约 {expected} 行，最早 {oldest}",
            flush=True,
        )

        if expected and len(records) >= expected:
            break

        height = int(driver.execute_script("return document.documentElement.scrollHeight"))
        stagnant = stagnant + 1 if height == last_height else 0
        last_height = height
        if stagnant >= 2:
            break

    if expected := _expected_rows(driver):
        if len(records) < expected:
            print(f"  ⚠ 抓到 {len(records)} 场，页面估算 {expected} 行，可能有少量遗漏", flush=True)
    return records


_DUMP_JS = """
const limit = arguments[0];
const rows = [...document.querySelectorAll('.ReactVirtualized__Table__row')].slice(0, limit);
const cells = rows.map(row =>
  [...row.querySelectorAll(':scope > [role="gridcell"]')].map(c => (c.textContent || '').trim())
);
const head = [...document.querySelectorAll('.ReactVirtualized__Table__headerRow [role="columnheader"]')]
  .map(c => (c.textContent || '').trim());
return { head, cells };
"""


def dump_cells(driver: webdriver.Edge, settings: Settings, mode: str, limit: int = 5) -> None:
    """打印前 N 行的原始单元格文本，用来确认各列含义。

    站点表格的列序没有文档，改动又悄无声息；与其猜「第 3 列是段位还是段位点」，
    不如把原文打出来对一次。只读操作，不改变抓取逻辑。
    """
    url = player_url(mode, settings.require_player())
    driver.get(url)
    wait_for_table(driver, 90)
    time.sleep(2)

    info = driver.execute_script(_DUMP_JS, limit)
    print(f"\n页面：{url}")
    print("表头：", " | ".join(info["head"]) or "（取不到表头）")
    for index, cells in enumerate(info["cells"], 1):
        print(f"第 {index} 行：")
        for col, text in enumerate(cells):
            print(f"  [{col}] {text!r}")


def save_records(path: Path, records: dict[str, dict]) -> int:
    """与已有清单合并（按 uuid 去重）后写回，保留历史抓到但本次未出现的对局。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, dict] = {}
    if path.exists():
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                if row.get("uuid"):
                    existing[row["uuid"]] = row
    existing.update(records)

    rows = sorted(existing.values(), key=lambda r: r["start_time"], reverse=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp, path)
    print(f"\n已保存 {len(rows)} 场 → {path}", flush=True)
    return len(rows)


def run(
    settings: Settings,
    *,
    modes: Iterable[str] | None = None,
    timeout: int = 90,
    profile: str = "crawl",
) -> int:
    """抓取入口：按人数版本分组抓，各写各的清单。"""
    player_id = settings.require_player()
    targets = list(modes or settings.modes)
    four = [m for m in targets if variant_of_mode(m) == "4p"]
    three = [m for m in targets if variant_of_mode(m) == "3p"]
    print(
        f"玩家 {settings.player_name}（牌谱屋 ID {player_id}）"
        f"  模式 {','.join(targets)}",
        flush=True,
    )

    total = 0
    driver = make_driver(profile, headless=settings.headless, eager=False)
    try:
        # 四麻与三麻段位互不相通，清单也分开存：混在一张表里，段位分会被另一套
        # 罚分表算错，而且「当前段位」到底是哪一个都说不清。
        for modes_group, path in ((four, settings.paipu_list), (three, settings.paipu_list_3p)):
            if not modes_group:
                continue
            saved_count = 0
            for mode in modes_group:
                try:
                    part = scrape_mode(driver, settings, mode, timeout)
                except CrawlError as exc:
                    print(f"  ⚠ 模式 {mode} 跳过：{exc}", flush=True)
                    continue
                if part:
                    saved_count = save_records(path, part)
            total += saved_count
    finally:
        close_quietly(driver)

    return total


def main(argv: list[str] | None = None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="python -m majoul crawl", description="抓取牌谱清单")
    ap.add_argument("--player-id", type=int, default=None, help="牌谱屋玩家 ID")
    ap.add_argument("--player-name", default=None, help="目录名与目标昵称，默认用 ID")
    ap.add_argument("--modes", default=None, help="模式码，如 16,12,9")
    ap.add_argument("--data-dir", type=Path, default=None)
    ap.add_argument("--timeout", type=int, default=90, help="每个页面等待表格的秒数")
    ap.add_argument("--headless", action="store_true", help="无头模式（更易触发风控）")
    ap.add_argument(
        "--dump-cells",
        type=int,
        default=0,
        metavar="N",
        help="只打印前 N 行的原始单元格文本，用于确认列含义（不写盘）",
    )
    args = ap.parse_args(argv)

    settings = Settings.load(
        player_id=args.player_id,
        player_name=args.player_name,
        data_dir=args.data_dir,
        modes=args.modes,
        headless=True if args.headless else None,
    )
    if args.dump_cells:
        driver = make_driver("crawl", headless=settings.headless, eager=False)
        try:
            dump_cells(driver, settings, settings.modes[0], args.dump_cells)
        finally:
            close_quietly(driver)
        return 0

    run(settings, timeout=args.timeout)
    return 0
