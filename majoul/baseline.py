"""抓取牌谱屋 DATA 页的「同段位平均值」公开聚合表。

页面：https://amae-koromo.sapk.ch/statistics/data-by-rank
它按房间（Throne / Jade / Gold）给出每个段位的：
1st~4th rate、Busting rate、Average rank、Win rate、Deal-in rate、
Call rate、Riichi rate、Tsumo rate、Exhaustive draw rate、Draw tenpai rate、
Matches played、Players recorded。

这是**聚合值**，没有玩家 ID 或牌谱链接，所以拿来做对照不涉及别人隐私，
也不必去抓别人的对局。抓一次存成静态 JSON，随站点一起发布。

口径限制写在这里：只取四麻南场（页面默认的 Throne/Jade/Gold 三个标签），
没有东场、没有三麻；段位是牌谱屋自己的层级代码，和本项目的 dan 字段一致。
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

from .browser import close_quietly, make_driver
from .config import WEB_DIR

URL = "https://amae-koromo.sapk.ch/statistics/data-by-rank"
URL_3P = "https://ikeda.sapk.ch/statistics/data-by-rank"
ROOMS = ("Throne", "Jade", "Gold")

COLUMNS = (
    "lvl", "firstRate", "secondRate", "thirdRate", "fourthRate",
    "bustingRate", "avgRank", "winRate", "dealInRate", "callRate",
    "riichiRate", "tsumoRate", "exhaustiveRate", "drawTenpaiRate",
    "matches", "players",
)
COLUMNS_3P = (
    "lvl", "firstRate", "secondRate", "thirdRate",
    "bustingRate", "avgRank", "winRate", "dealInRate", "callRate",
    "riichiRate", "tsumoRate", "exhaustiveRate", "drawTenpaiRate",
    "matches", "players",
)
PERCENT_FIELDS = {
    "firstRate", "secondRate", "thirdRate", "fourthRate", "bustingRate",
    "winRate", "dealInRate", "callRate", "riichiRate", "tsumoRate",
    "exhaustiveRate", "drawTenpaiRate",
}

_READ_TABLE = """
const rows = [...document.querySelectorAll('table')][0].querySelectorAll('tr');
return [...rows].map(tr => [...tr.querySelectorAll('th,td')].map(td => (td.textContent||'').trim()))
  .filter(r => r.length >= 14);
"""


def _num(value: str, field: str) -> float | None:
    raw = value.replace("%", "").replace(",", "").strip()
    if not raw:
        return None
    try:
        v = float(raw)
    except ValueError:
        return None
    if field in PERCENT_FIELDS:
        return round(v / 100, 5)
    return int(v) if field in ("matches", "players") else v


def _wait_labels(driver, timeout: float = 20.0) -> None:
    """React 页面是异步渲染的，固定 sleep 会在慢网络下拿到空壳。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if driver.execute_script(
            "return [...document.querySelectorAll('label')].some(e => ['Throne','Jade','Gold'].includes((e.textContent||'').trim()));"
        ):
            return
        time.sleep(0.5)
    raise SystemExit("等待牌谱屋房间标签超时——先看页面是否被风控挡住")


_TABLE_SIGNATURE_JS = """
const t = document.querySelectorAll('table');
if (!t.length) return '';
const trs = t[0].querySelectorAll('tr');
return trs.length > 1
  ? [...trs].slice(1, 4).map(r => (r.textContent || '').trim().slice(0, 60)).join('|')
  : '';
"""


def _wait_table_stable(driver, timeout: float = 15.0, settle: int = 2) -> None:
    """表格连续采样 settle 次不变，才认为渲染完成。

    固定 sleep 在两个方向都会错：等太短拿到旧表，等太久浪费时间。切换房间本身
    不需要「等变化」——第一次进来默认就是 Throne，点它内容不变，等变化会超时。
    所以判据是「稳定」而不是「变化」。
    """
    deadline = time.time() + timeout
    last = None
    same = 0
    while time.time() < deadline:
        sig = driver.execute_script(_TABLE_SIGNATURE_JS)
        if sig:
            if sig == last:
                same += 1
                if same >= settle:
                    return
            else:
                same = 0
                last = sig
        time.sleep(0.4)
    raise SystemExit("等待牌谱屋表格渲染超时——可能被风控或页面结构变化")


def fetch_room(driver, room: str, *, url: str = URL, columns: tuple[str, ...] = COLUMNS) -> dict[str, dict]:
    driver.get(url)
    _wait_labels(driver)
    # execute_script 执行的是脚本本身，不是把一个箭头函数调用掉；
    # 参数只能通过 arguments[0] 取，写成 (name)=>{} 会静默返回 None。
    clicked = driver.execute_script(
        """
        const name = arguments[0];
        const label = [...document.querySelectorAll('label')].find(
            e => (e.textContent || '').trim() === name
        );
        if (!label) return false;
        label.click();
        return true;
        """,
        room,
    )
    if not clicked:
        raise SystemExit(f"页面上找不到房间标签 {room}，牌谱屋改版了——先看页面再改代码")
    _wait_table_stable(driver)

    raw = driver.execute_script(_READ_TABLE)
    if not raw or len(raw) < 2:
        raise SystemExit(f"{room} 的表格为空，可能被风控挡住了")

    out: dict[str, dict] = {}
    for row in raw[1:]:
        lvl = row[0]
        if not lvl:
            continue
        item: dict[str, object] = {}
        for field, value in zip(columns[1:], row[1:]):
            item[field] = _num(value, field)
        if item.get("avgRank") is None:
            continue
        out[lvl] = item
    return out


def run(out: Path = WEB_DIR / "data" / "baseline.json", *, with_3p: bool = True) -> Path:
    driver = make_driver("baseline", headless=True, window=(1440, 1000), eager=False)
    rooms: dict[str, dict] = {}
    rooms_3p: dict[str, dict] = {}
    try:
        for room in ROOMS:
            rooms[room] = fetch_room(driver, room, url=URL, columns=COLUMNS)
            print(f"  4p {room}: {len(rooms[room])} 个段位", flush=True)
        if with_3p:
            for room in ROOMS:
                rooms_3p[room] = fetch_room(driver, room, url=URL_3P, columns=COLUMNS_3P)
                print(f"  3p {room}: {len(rooms_3p[room])} 个段位", flush=True)
    finally:
        close_quietly(driver)

    payload = {
        "source": URL,
        "source3p": URL_3P,
        "fetchedAt": datetime.now().isoformat(timespec="seconds"),
        "scope": "四麻与三麻南场 · 牌谱屋 DATA 页的段位聚合值，非个人数据",
        "rooms": rooms,
        "rooms3p": rooms_3p,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"已生成 {out}（{out.stat().st_size / 1024:.0f} KB）", flush=True)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m majoul baseline",
        description="抓取牌谱屋公开段位基准（聚合值，不消耗额度）",
    )
    ap.add_argument("--out", type=Path, default=WEB_DIR / "data" / "baseline.json")
    args = ap.parse_args(argv)
    run(args.out)
    return 0
