"""sync 自动增量模式探测的单元测试。"""

from __future__ import annotations

from unittest.mock import patch

from majoul import sync


class _FakeResp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


def test_discover_modes_returns_only_modes_with_remote_delta(tmp_path):
    # 本地已有 Gold 2 局、Jade 1 局
    (tmp_path / "paipu_list.csv").write_text(
        "uuid,room\nu1,Gold\nu2,Gold\nu3,Jade\n",
        encoding="utf-8",
    )

    remote_counts = {"16": 0, "15": 0, "12": 3, "11": 0, "9": 2, "8": 1}

    def fake_get(url, headers=None, timeout=15):
        mode = url.split("mode=")[-1]
        return _FakeResp(200, {"count": remote_counts[mode]})

    with patch.object(sync.requests, "get", side_effect=fake_get):
        got = sync.discover_modes(999, tmp_path, variant="4p")

    # Jade 远端 3 > 本地 1，Gold East 远端 1 > 本地 0；Gold 远端 2 == 本地 2 不应抓取
    assert got == ["12", "8"]


def test_discover_modes_3p_uses_pl3_and_3p_csv(tmp_path):
    (tmp_path / "paipu_list_3p.csv").write_text(
        "uuid,room\nu1,Jade\n",
        encoding="utf-8",
    )
    seen_urls = []

    def fake_get(url, headers=None, timeout=15):
        seen_urls.append(url)
        mode = url.split("mode=")[-1]
        return _FakeResp(200, {"count": 5 if mode == "24" else 0})

    with patch.object(sync.requests, "get", side_effect=fake_get):
        got = sync.discover_modes(999, tmp_path, variant="3p")

    assert got == ["24"]
    assert all("/pl3/player_stats/" in u for u in seen_urls)


def test_discover_modes_treats_request_failure_as_having_delta(tmp_path, capsys):
    import requests

    def fake_get(url, headers=None, timeout=15):
        mode = url.split("mode=")[-1]
        if mode == "12":
            raise requests.Timeout("timed out")
        if mode == "9":
            return _FakeResp(502, {})
        return _FakeResp(200, {"count": 0})

    with patch.object(sync.requests, "get", side_effect=fake_get):
        got = sync.discover_modes(999, tmp_path, variant="4p")

    assert got == ["12", "9"]
    out = capsys.readouterr().out
    assert "模式 12" in out and "按有增量处理" in out
    assert "模式 9" in out and "HTTP 502" in out


def test_discover_modes_treats_404_as_zero_games(tmp_path):
    def fake_get(url, headers=None, timeout=15):
        mode = url.split("mode=")[-1]
        if mode == "12":
            return _FakeResp(200, {"count": 2})
        return _FakeResp(404, {})

    with patch.object(sync.requests, "get", side_effect=fake_get):
        got = sync.discover_modes(999, tmp_path, variant="4p")

    assert got == ["12"]


def test_discover_mode_deltas_returns_room_counts_and_fallback(tmp_path):
    (tmp_path / "paipu_list.csv").write_text("uuid,room\nu1,Jade\n", encoding="utf-8")

    def fake_get(url, headers=None, timeout=15):
        mode = url.split("mode=")[-1]
        if mode == "12":
            return _FakeResp(200, {"count": 4})
        if mode == "9":
            return _FakeResp(503, {})
        return _FakeResp(404, {})

    with patch.object(sync.requests, "get", side_effect=fake_get):
        deltas = sync.discover_mode_deltas(999, tmp_path, variant="4p")

    assert len(deltas) == 2
    assert deltas[0]["mode"] == "12"
    assert deltas[0]["room"] == "Jade"
    assert deltas[0]["local"] == 1
    assert deltas[0]["remote"] == 4
    assert deltas[0]["delta"] == 3
    assert deltas[0]["fallback"] is False
    assert deltas[1]["mode"] == "9"
    assert deltas[1]["fallback"] is True
    assert deltas[1]["delta"] is None
