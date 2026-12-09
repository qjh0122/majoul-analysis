"""数据集索引：多份数据集时生成 index.json，单份时不生成。"""

from __future__ import annotations

import json
from pathlib import Path

from majoul import datasets


def _write_dataset(path, *, name="玩家", games=10, last="2026-01-01T00:00:00", build=1):
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schemaVersion": "1.2",
        "model": f"{build}.1b",
        "player": {"name": name, "sapkId": 123},
        "stats": {"total": games, "analyzed": games, "lastGame": last},
        "games": [{} for _ in range(games)],
        "importedAt": "2026-01-02T00:00:00",
    }
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_single_dataset_still_writes_index(tmp_path):
    """即使只有一份也写索引：前端靠它判断要不要显示切换器。

    让文件缺席会换来一次 404，控制台红字会让人以为页面坏了；切换器由前端按
    数量隐藏，不需要靠文件不存在来表达。
    """
    _write_dataset(tmp_path / "data" / "dataset.json")
    target = datasets.write(tmp_path)
    assert target is not None
    body = json.loads(target.read_text(encoding="utf-8"))
    assert len(body["datasets"]) == 1


def test_index_lists_all_datasets_sorted_by_latest_game(tmp_path):
    _write_dataset(tmp_path / "data" / "dataset.json", name="甲", games=100, last="2026-01-01T00:00:00")
    _write_dataset(tmp_path / "data" / "dataset-乙.json", name="乙", games=50, last="2026-03-01T00:00:00")

    target = datasets.write(tmp_path)
    assert target is not None
    body = json.loads(target.read_text(encoding="utf-8"))
    assert [d["name"] for d in body["datasets"]] == ["乙", "甲"]
    assert body["datasets"][0]["file"] == "data/dataset-乙.json"
    assert body["datasets"][0]["games"] == 50


def test_index_entry_carries_only_summary_fields(tmp_path):
    """索引只放页面需要的摘要；塞统计进去等于维护第二套口径。"""
    _write_dataset(tmp_path / "data" / "dataset.json")
    _write_dataset(tmp_path / "data" / "dataset-b.json", name="乙")
    body = json.loads(datasets.write(tmp_path).read_text(encoding="utf-8"))
    assert set(body["datasets"][0]) == {
        "file", "primary", "variant", "name", "sapkId", "games", "analyzed",
        "lastGame", "importedAt", "model", "roomLabel",
    }


def test_corrupt_json_is_skipped(tmp_path):
    _write_dataset(tmp_path / "data" / "dataset.json")
    bad = tmp_path / "data" / "dataset-bad.json"
    bad.write_text("{不是 json", encoding="utf-8")
    _write_dataset(tmp_path / "data" / "dataset-b.json", name="乙")
    items = datasets.scan(tmp_path)
    assert [d["name"] for d in items] == ["乙", "玩家"]


def test_non_dataset_json_is_skipped(tmp_path):
    _write_dataset(tmp_path / "data" / "dataset.json")
    (tmp_path / "data" / "dataset-meta.json").write_text('{"foo": 1}', encoding="utf-8")
    _write_dataset(tmp_path / "data" / "dataset-b.json", name="乙")
    assert [d["name"] for d in datasets.scan(tmp_path)] == ["乙", "玩家"]


def test_removing_last_dataset_removes_index(tmp_path):
    """一份都不剩时索引必须删掉，否则页面会拿一份指向不存在文件的清单。"""
    _write_dataset(tmp_path / "data" / "dataset.json")
    assert datasets.write(tmp_path) is not None

    (tmp_path / "data" / "dataset.json").unlink()
    assert datasets.write(tmp_path) is None
    assert not (tmp_path / "data" / "index.json").exists()


def test_missing_data_dir_is_not_an_error(tmp_path):
    assert datasets.scan(tmp_path) == []
    assert datasets.write(tmp_path) is None


def test_primary_falls_back_to_dataset_json(tmp_path):
    """没有 default.json 时，默认仍是 dataset.json。索引按最近对局排序，但排序不等于默认。"""
    _write_dataset(tmp_path / "data" / "dataset.json", name="本人", last="2026-01-01T00:00:00")
    _write_dataset(tmp_path / "data" / "dataset-乙.json", name="朋友", last="2026-06-01T00:00:00")
    datasets.write(tmp_path)
    items = json.loads((tmp_path / "data" / "index.json").read_text(encoding="utf-8"))["datasets"]
    assert [d["name"] for d in items] == ["朋友", "本人"]
    assert [d["primary"] for d in items] == [False, True]


def test_primary_follows_default_json(tmp_path):
    """主号换了只改 web/data/default.json，不改代码：换号是配置，不是发版。"""
    _write_dataset(tmp_path / "data" / "dataset.json", name="旧主号", last="2026-01-01T00:00:00")
    _write_dataset(tmp_path / "data" / "dataset-新.json", name="新主号", last="2026-06-01T00:00:00")
    (tmp_path / "data" / "default.json").write_text('{"4p": "dataset-新.json"}', encoding="utf-8")

    datasets.write(tmp_path)
    items = json.loads((tmp_path / "data" / "index.json").read_text(encoding="utf-8"))["datasets"]
    prim = {d["name"]: d["primary"] for d in items}
    assert prim == {"新主号": True, "旧主号": False}


def test_default_selection_prefers_primary_over_order(tmp_path):
    """首屏默认必须是主数据集：索引按最近对局排序，但不该由排序决定默认。"""
    root = Path(__file__).resolve().parent.parent
    src = (root / "web" / "js" / "main.js").read_text(encoding="utf-8")
    # 先按 variant 收窄，再在候选里找 primary：三麻与四麻各有各的主数据集
    assert "primary?.file" in src
    # 主号换过时，浏览器记住的旧数据集要作废，否则改了配置仍一直打开旧主号
    assert "PRIMARY_KEY" in src

    py = (root / "majoul" / "datasets.py").read_text(encoding="utf-8")
    assert 'DEFAULT_NAME = "default.json"' in py
    # 主号的文件名在本地配置里，不写进代码——否则牌谱屋 ID 会进公开仓库
    assert 'path.name in ("dataset.json", "dataset-3p.json")' not in py


def test_picker_has_a_mobile_entry_point(tmp_path):
    """侧栏在窄屏是 display:none，只放侧栏入口等于手机上换不了人。"""
    root = Path(__file__).resolve().parent.parent / "web"
    html = (root / "index.html").read_text(encoding="utf-8")
    main = (root / "js" / "main.js").read_text(encoding="utf-8")
    assert 'id="datasetSelectMobile"' in html
    assert "datasetSelectMobile" in main
