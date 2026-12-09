"""路径与运行参数。

优先级：命令行参数 > 环境变量 > 项目根 ``.env`` > 内置默认值。

项目只认一个玩家标识：牌谱屋（amae-koromo）玩家 ID，即个人主页
``https://amae-koromo.sapk.ch/player/<ID>/<mode>`` 里的数字。
雀魂的好友 ID 与它无关，本项目不需要。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "web"
DATA_ROOT = ROOT / "data"
CACHE_DIR = ROOT / ".cache"
ENV_FILE = ROOT / ".env"
REPORT_FILE = ROOT / "report.html"

# 房间模式码：16 王座 / 12 玉 / 9 金 / 8 银。
# 牌谱屋只收录金之间及以上，选 8 通常抓不到东西。
# 南场三档 + 东场三档：东风战与半庄共用一条段位曲线，漏了东场曲线就断在半路
DEFAULT_MODES = "16,15,12,11,9,8"
MODE_LABELS = {"16": "王座间", "12": "玉之间", "9": "金之间", "8": "银之间"}

# mjai 默认模型版本，仅用于报表标注。切换模型后旧数据不可与新数据混算。
MODEL_TAG = "4.1b"


def read_dotenv(path: Path = ENV_FILE) -> dict[str, str]:
    """解析 ``KEY=VALUE`` 形式的 .env，忽略注释与空行。"""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _pick(name: str, dotenv: dict[str, str], default: str | None = None) -> str | None:
    if os.environ.get(name):
        return os.environ[name]
    if dotenv.get(name):
        return dotenv[name]
    return default


def normalize_modes(value: str | None) -> tuple[str, ...]:
    """接受 ``16.12.9``、``16,12,9``、``[16, 12]`` 等写法，统一成元组。"""
    if not value:
        return tuple(m.strip() for m in DEFAULT_MODES.split(","))
    text = str(value).strip().strip("[]")
    if "," not in text and "." in text:
        text = text.replace(".", ",")
    modes = tuple(m.strip() for m in text.split(",") if m.strip())
    return modes or tuple(DEFAULT_MODES.split(","))


@dataclass(frozen=True)
class Settings:
    """一次运行需要的全部参数。"""

    player_id: int | None
    player_name: str
    modes: tuple[str, ...]
    data_dir: Path
    headless: bool
    captcha_key: str

    @property
    def paipu_list(self) -> Path:
        return self.data_dir / "paipu_list.csv"

    @property
    def paipu_list_3p(self) -> Path:
        """三麻清单。四麻三麻段位互不相通，两份清单也不混在一起。"""
        return self.data_dir / "paipu_list_3p.csv"

    @property
    def results(self) -> Path:
        return self.data_dir / "mortal_results.csv"

    def require_player(self) -> int:
        if not self.player_id:
            raise SystemExit(
                "缺少牌谱屋玩家 ID。请在 .env 里设置 SAPK_PLAYER_ID，"
                "或加 --player-id。"
            )
        return int(self.player_id)

    @classmethod
    def load(
        cls,
        *,
        player_id: int | None = None,
        player_name: str | None = None,
        data_dir: Path | None = None,
        modes: str | None = None,
        headless: bool | None = None,
    ) -> "Settings":
        dotenv = read_dotenv()

        raw_id = player_id or _pick("SAPK_PLAYER_ID", dotenv)
        try:
            pid = int(raw_id) if raw_id else None
        except (TypeError, ValueError):
            raise SystemExit(f"SAPK_PLAYER_ID 不是数字：{raw_id!r}")

        # 换人跑时不能沿用 .env 里那个名字，否则第二个玩家的数据集会顶着主号的名字。
        # 显式给了 --player-id 就以它为准：先找已有数据集里的显示名，再退回 ID。
        env_pid = _pick("SAPK_PLAYER_ID", dotenv)
        switched = player_id is not None and str(player_id) != str(env_pid or "")
        if player_name:
            name = player_name
        elif switched and pid:
            name = known_player_name(pid) or str(pid)
        else:
            name = _pick("SAPK_PLAYER_NAME", dotenv) or (str(pid) if pid else "sample")
        if data_dir:
            directory = Path(data_dir)
        elif pid and not (DATA_ROOT / name).exists():
            # 目录按 ID 建（data/<id>），显示名可以是昵称；已有同名目录时沿用，
            # 兼容早期按名字建目录的老数据。
            directory = DATA_ROOT / str(pid)
        else:
            directory = DATA_ROOT / name

        if headless is None:
            headless = _pick("HEADLESS", dotenv, "0") == "1"

        return cls(
            player_id=pid,
            player_name=name,
            modes=normalize_modes(modes or _pick("SAPK_MODES", dotenv)),
            data_dir=directory,
            headless=headless,
            captcha_key=(_pick("YESCAPTCHA_KEY", dotenv) or "").strip(),
        )


def known_player_name(player_id: int) -> str | None:
    """从已产出的数据集里找这个 ID 的显示名，省得每次换人都要手打昵称。

    只读 ``web/data`` 下的索引与 dataset，找不到就返回 None（调用方退回 ID）。
    """
    candidates: list[str] = []

    index = WEB_DIR / "data" / "index.json"
    if index.exists():
        try:
            entries = json.loads(index.read_text(encoding="utf-8")).get("datasets") or []
        except (OSError, ValueError):
            entries = []
        for item in entries:
            if str(item.get("sapkId")) == str(player_id) and item.get("name"):
                candidates.append(str(item["name"]))

    target = WEB_DIR / "data" / f"dataset-{player_id}.json"
    if target.exists():
        try:
            player = json.loads(target.read_text(encoding="utf-8")).get("player") or {}
        except (OSError, ValueError):
            player = {}
        if player.get("name"):
            candidates.append(str(player["name"]))

    return candidates[0] if candidates else None


def browser_profile(name: str) -> Path:
    """浏览器配置目录。每个并发 worker 必须用独立目录，否则 Chromium 会抢锁。"""
    return CACHE_DIR / "browser" / name
