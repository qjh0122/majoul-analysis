"""dataset 的默认输出：合成数据与别人的数据都不能落到主数据集上。

踩过的坑：``dataset`` 的默认输出曾是 ``web/data/dataset.json``，照 README 的快速开始
跑一遍合成数据，线上主数据集就被 240 局样例覆盖，而且样例会带着 ``.env`` 里的真实 ID。
"""

from pathlib import Path

from majoul import dataset
from majoul.config import Settings


def _settings(**overrides) -> Settings:
    base = dict(
        player_id=None,
        player_name="示例玩家",
        modes=("9",),
        data_dir=Path("data/sample"),
        headless=False,
        captcha_key="",
    )
    base.update(overrides)
    return Settings(**base)


def test_sample_dir_never_writes_web_data():
    out = dataset.default_out(_settings(), primary_id=17848591)

    assert out.name == "dataset-sample.json"
    assert "build" in out.parts
    assert "web" not in out.parts


def test_other_player_gets_own_file():
    out = dataset.default_out(
        _settings(player_id=222, data_dir=Path("data/222")), primary_id=111
    )

    assert out.name == "dataset-222.json"
    assert out.parent.name == "data"


def test_primary_player_keeps_default():
    out = dataset.default_out(
        _settings(player_id=111, data_dir=Path("data/111")), primary_id=111
    )

    assert out == dataset.DEFAULT_OUT


def test_sample_dir_detection():
    assert dataset.is_sample_dir(Path("data/sample"))
    assert dataset.is_sample_dir(Path("build/sample"))
    assert not dataset.is_sample_dir(Path("data/16955963"))
