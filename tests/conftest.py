"""测试公用构造器。

这里的每个构造器都刻意只填「被测函数真正读到的字段」，而不是复制一份完整的
dataset schema——否则 schema 一改，测试就要跟着改，最后变成照抄实现。
"""

from __future__ import annotations

import pytest


@pytest.fixture
def game_factory():
    """造一局最小可用的对局记录（dataset 层的 games 元素）。"""

    def make(
        *,
        dan: str | None = "Ms1",
        room: str = "Jade",
        rank: int = 1,
        score_delta: int = 0,
        start: str = "2026-01-01T00:00:00",
        rating: float | None = 85.0,
        uuid: str = "u1",
    ) -> dict:
        return {
            "uuid": uuid,
            "dan": dan,
            "room": room,
            "rank": rank,
            "scoreDelta": score_delta,
            "startTime": start,
            "rating": rating,
        }

    return make
