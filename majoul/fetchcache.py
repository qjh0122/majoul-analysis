"""同一份报告 JSON 在一次进程里只下载一次。

``reports`` 与 ``decisions`` 读的是同一个静态文件（结果页 ``?data=`` 指向的 JSON），
以前各下载一遍；``sync`` 里两步连着跑，缓存命中后请求数减半。

只在进程内有效、不落盘：单份 1–3 MB，落盘没有收益，而且报告文件按 hash 命名、
可能被站点复用，跨进程缓存反而会读到旧内容。
"""

from __future__ import annotations

import threading
import time

import requests

# 一局的原始 JSON 几十万到几百万字符，60 份足够覆盖两个回填步骤的并发窗口
_MAX_ENTRIES = 60
_CACHE: dict[str, dict] = {}
_LOCK = threading.Lock()


def clear() -> None:
    with _LOCK:
        _CACHE.clear()


def cached(url: str) -> bool:
    with _LOCK:
        return url in _CACHE


def download(
    session: requests.Session,
    url: str,
    *,
    retries: int = 3,
    timeout: int = 30,
) -> dict | None:
    """取原始 JSON；命中缓存直接返回。404 视为没有报告，不重试。"""
    with _LOCK:
        if url in _CACHE:
            return _CACHE[url]

    for attempt in range(retries):
        try:
            resp = session.get(url, timeout=timeout)
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            doc = resp.json()
        except (requests.RequestException, ValueError):
            if attempt == retries - 1:
                return None
            time.sleep(1.5 * (attempt + 1))
            continue

        with _LOCK:
            if len(_CACHE) >= _MAX_ENTRIES:
                _CACHE.clear()
            _CACHE[url] = doc
        return doc

    return None
