"""跑谱编排：分片合并与已完成集合。

merge 是「中断后还能恢复」的关键——它必须幂等、不能丢列、不能把没评分的行写回去。
"""

from __future__ import annotations

import csv

import pytest

from majoul import batch
from majoul.review import FIELDS


def _row(uuid: str, rating: str = "88.0", start: str = "2026-01-01 00:00:00") -> dict:
    return {
        "uuid": uuid,
        "start_time": start,
        "score": "30000",
        "rank": "1",
        "room": "Jade",
        "rating": rating,
        "match_rate": "0.8",
        "matches": "20",
        "total": "25",
        "paipu_url": "http://p",
        "report_url": "http://r",
    }


def _write(path, rows, fieldnames=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames or FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def test_merge_combines_shards_and_removes_them(tmp_path):
    _write(tmp_path / "mortal_results.csv", [_row("a")])
    _write(tmp_path / "mortal_results_w0.csv", [_row("b")])
    _write(tmp_path / "mortal_results_w1.csv", [_row("c")])
    (tmp_path / "_todo_0.csv").write_text("uuid\nx\n", encoding="utf-8")

    total = batch.merge(tmp_path)

    assert total == 3
    assert not list(tmp_path.glob("mortal_results_w*.csv"))
    assert not list(tmp_path.glob("_todo_*.csv"))
    assert batch.done_uuids(tmp_path) == {"a", "b", "c"}


def test_merge_is_idempotent(tmp_path):
    _write(tmp_path / "mortal_results.csv", [_row("a"), _row("b")])
    first = batch.merge(tmp_path)
    second = batch.merge(tmp_path)
    assert first == second == 2
    assert batch.done_uuids(tmp_path) == {"a", "b"}


def test_merge_drops_rows_without_rating(tmp_path):
    # 没评分的行如果被写回主表，done_uuids 会误判为「已完成」，那局就再也不会重跑
    _write(tmp_path / "mortal_results.csv", [_row("a"), _row("b", rating="")])
    assert batch.merge(tmp_path) == 1
    assert batch.done_uuids(tmp_path) == {"a"}


def test_merge_refuses_unknown_columns(tmp_path):
    """review.FIELDS 没跟上时宁可报错，也不要静默丢掉那一列。"""
    _write(
        tmp_path / "mortal_results_w0.csv",
        [dict(_row("a"), new_metric="1.23")],
        fieldnames=[*FIELDS, "new_metric"],
    )
    with pytest.raises(SystemExit) as exc:
        batch.merge(tmp_path)
    assert "new_metric" in str(exc.value)


def test_merge_sorts_by_time_desc(tmp_path):
    _write(
        tmp_path / "mortal_results.csv",
        [_row("old", start="2026-01-01 00:00:00"), _row("new", start="2026-02-01 00:00:00")],
    )
    batch.merge(tmp_path)
    with (tmp_path / "mortal_results.csv").open(encoding="utf-8-sig", newline="") as handle:
        assert [r["uuid"] for r in csv.DictReader(handle)] == ["new", "old"]


def test_later_shard_wins_on_conflict(tmp_path):
    _write(tmp_path / "mortal_results.csv", [_row("a", rating="70.0")])
    _write(tmp_path / "mortal_results_w0.csv", [_row("a", rating="90.0")])
    batch.merge(tmp_path)
    with (tmp_path / "mortal_results.csv").open(encoding="utf-8-sig", newline="") as handle:
        assert next(iter(csv.DictReader(handle)))["rating"] == "90.0"


def test_done_uuids_needs_rating(tmp_path):
    _write(tmp_path / "mortal_results.csv", [_row("a"), _row("b", rating="")])
    assert batch.done_uuids(tmp_path) == {"a"}


def test_merge_of_empty_dir_does_not_create_file(tmp_path):
    # 完全没跑过时不要凭空写一个只有表头的文件，下游会以为「跑过但全失败」
    assert batch.merge(tmp_path) == 0
    assert not (tmp_path / "mortal_results.csv").exists() or batch.done_uuids(tmp_path) == set()
