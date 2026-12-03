"""换玩家跑：显示名、数据目录、产物路径都不能沿用主号的。"""

from pathlib import Path

from majoul import config, fetchcache


class _Resp:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("http error")

    def json(self):
        return self._payload


class _Session:
    def __init__(self, payload=None, status=200):
        self.calls = 0
        self._payload = payload or {}
        self.status = status

    def get(self, url, timeout=30):
        self.calls += 1
        return _Resp(self._payload, self.status)


def _env(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(config, "read_dotenv", lambda path=config.ENV_FILE: {
        "SAPK_PLAYER_ID": "111",
        "SAPK_PLAYER_NAME": "主号",
    })
    monkeypatch.setattr(config, "DATA_ROOT", tmp_path / "data")
    monkeypatch.setattr(config, "WEB_DIR", tmp_path / "web")


def test_switch_player_uses_id_dir_and_known_name(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    monkeypatch.setattr(config, "known_player_name", lambda pid: "二号" if pid == 222 else None)

    settings = config.Settings.load(player_id=222)

    assert settings.player_id == 222
    assert settings.player_name == "二号"  # 不沿用 .env 里主号的名字
    assert settings.data_dir == tmp_path / "data" / "222"


def test_switch_player_falls_back_to_id(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)
    monkeypatch.setattr(config, "known_player_name", lambda pid: None)

    settings = config.Settings.load(player_id=333)

    assert settings.player_name == "333"
    assert settings.data_dir == tmp_path / "data" / "333"


def test_main_player_keeps_env_name(monkeypatch, tmp_path):
    _env(monkeypatch, tmp_path)

    settings = config.Settings.load()

    assert settings.player_name == "主号"
    # 目录按 ID 建；显示名只进报表，不进路径
    assert settings.data_dir == tmp_path / "data" / "111"


def test_existing_named_dir_wins(monkeypatch, tmp_path):
    """早期按名字建目录的老数据仍要能续跑。"""
    _env(monkeypatch, tmp_path)
    (tmp_path / "data" / "老数据").mkdir(parents=True)
    # 主号走 env 名字分支，目录已存在 → 沿用
    settings = config.Settings.load(player_name="老数据")
    assert settings.data_dir == tmp_path / "data" / "老数据"


def test_download_caches_per_url():
    fetchcache.clear()
    session = _Session({"review": {}})

    first = fetchcache.download(session, "https://x/report/a.json")
    second = fetchcache.download(session, "https://x/report/a.json")

    assert first is second
    assert session.calls == 1  # reports 与 decisions 共用一次下载


def test_download_404_is_not_cached():
    fetchcache.clear()
    session = _Session({}, status=404)

    assert fetchcache.download(session, "https://x/report/b.json") is None
    assert fetchcache.download(session, "https://x/report/b.json") is None
    assert session.calls == 2  # 缺报告不缓存，避免把「暂时没有」固化下来
