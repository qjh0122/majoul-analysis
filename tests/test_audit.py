"""数据对齐审计：它正是「别再用一次性脚本人肉比对」这件事的保障。"""

from __future__ import annotations

import csv
import json

from majoul import audit, dataset

FIELDS = {
    "paipu_list.csv": ["uuid", "paipu_url", "start_time", "score", "rank", "room", "dan", "opp_dan"],
    "mortal_results.csv": ["uuid", "start_time", "score", "rank", "room", "rating", "match_rate", "matches", "total", "paipu_url", "report_url"],
    "mortal_stats.csv": ["uuid", "kyokus", "agari", "tsumo", "houjuu", "ryukyoku", "reach", "furo", "furo_hands", "agari_points", "houjuu_points", "final_score", "final_rank"],
    "mortal_decisions.csv": ["uuid", "kyoku", "honba", "junme", "tehai", "actual", "expected", "confidence", "shanten"],
    "mortal_junme.csv": ["uuid", "junme", "decisions", "deviations"],
}


def _write(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as h:
        w = csv.DictWriter(h, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


def _setup(tmp_path, n=3):
    data = tmp_path / "data"
    data.mkdir()
    ids = [f"u{i}" for i in range(n)]
    _write(
        data / "paipu_list.csv", FIELDS["paipu_list.csv"],
        [{"uuid": u, "paipu_url": "http://p", "start_time": f"2026-01-0{i+1} 10:00:00",
          "score": 30000 + i * 1000, "rank": 1, "room": "Jade", "dan": "Ms1", "opp_dan": "8"} for i, u in enumerate(ids)],
    )
    _write(
        data / "mortal_results.csv", FIELDS["mortal_results.csv"],
        [{"uuid": u, "start_time": f"2026-01-0{i+1} 10:00:00", "score": 30000 + i * 1000,
          "rank": 1, "room": "Jade", "rating": 85.0, "match_rate": 77.0, "matches": 20,
          "total": 26, "paipu_url": "http://p", "report_url": "http://r"} for i, u in enumerate(ids)],
    )
    _write(
        data / "mortal_stats.csv", FIELDS["mortal_stats.csv"],
        [{"uuid": u, "kyokus": 8, "agari": 2, "tsumo": 1, "houjuu": 1, "ryukyoku": 1,
          "reach": 2, "furo": 1, "furo_hands": 1, "agari_points": 10000,
          "houjuu_points": -5000, "final_score": 30000 + i * 1000, "final_rank": 1}
         for i, u in enumerate(ids)],
    )
    _write(
        data / "mortal_decisions.csv", FIELDS["mortal_decisions.csv"],
        [{"uuid": u, "kyoku": 0, "honba": 0, "junme": j, "tehai": "1m", "actual": "打 1m",
          "expected": "打 2m", "confidence": 0.8, "shanten": 1}
         for u in ids for j in (2, 3)],
    )
    _write(
        data / "mortal_junme.csv", FIELDS["mortal_junme.csv"],
        [{"uuid": u, "junme": j, "decisions": 5, "deviations": 1} for u in ids for j in (2, 3)],
    )

    payload = dataset.build(dataset.load_games(data), "测试", 1)
    target = tmp_path / "dataset.json"
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return data, target


def test_fully_aligned_dataset_passes(tmp_path):
    data, target = _setup(tmp_path)
    rep = audit.audit(data, target)
    assert rep.ok, rep.errors
    assert "全部对齐" in rep.text()
    assert "513" not in rep.text()  # 不写死样本数


def test_missing_score_layer_is_an_error(tmp_path):
    data, target = _setup(tmp_path)
    (data / "mortal_results.csv").unlink()
    rep = audit.audit(data, target)
    assert not rep.ok
    assert any("评分结果" in e and "缺" in e for e in rep.errors)


def test_orphan_uuid_is_an_error(tmp_path):
    data, target = _setup(tmp_path)
    with (data / "mortal_results.csv").open("a", encoding="utf-8", newline="") as h:
        w = csv.DictWriter(h, fieldnames=FIELDS["mortal_results.csv"])
        w.writerow({"uuid": "orphan", "rating": "80"})
    rep = audit.audit(data, target)
    assert not rep.ok
    assert any("孤儿" in e for e in rep.errors)


def test_tampered_dataset_field_is_detected(tmp_path):
    data, target = _setup(tmp_path)
    payload = json.loads(target.read_text(encoding="utf-8"))
    payload["games"][0]["scoreDelta"] += 1000
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    rep = audit.audit(data, target)
    assert not rep.ok
    assert any("scoreDelta" in e for e in rep.errors)


def test_tampered_pt_is_detected(tmp_path):
    data, target = _setup(tmp_path)
    payload = json.loads(target.read_text(encoding="utf-8"))
    payload["games"][0]["pt"] = 999
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    rep = audit.audit(data, target)
    assert not rep.ok
    assert any("pt=" in e for e in rep.errors)


def test_invalid_junme_ratio_is_an_error(tmp_path):
    data, target = _setup(tmp_path)
    with (data / "mortal_junme.csv").open("w", encoding="utf-8", newline="") as h:
        w = csv.DictWriter(h, fieldnames=FIELDS["mortal_junme.csv"])
        w.writeheader()
        w.writerow({"uuid": "u0", "junme": 2, "decisions": 2, "deviations": 3})
    rep = audit.audit(data, target)
    assert not rep.ok
    assert any("巡目统计异常" in e for e in rep.errors)


def test_score_gap_is_only_a_warning(tmp_path):
    """流局立棒是已知口径差异，不能让审计失败。"""
    data, target = _setup(tmp_path)
    path = data / "mortal_stats.csv"
    rows = list(csv.DictReader(path.open(encoding="utf-8-sig", newline="")))
    rows[0]["final_score"] = str(int(rows[0]["final_score"]) - 1000)
    _write(path, FIELDS["mortal_stats.csv"], rows)
    rep = audit.audit(data, target)
    assert rep.ok
    assert any("立棒" in w for w in rep.warns)


def test_east_room_skips_baseline_room_check(tmp_path):
    """牌谱屋 DATA 基准表只含四麻南场，东场对局不应导致 audit 失败。"""
    data, target = _setup(tmp_path)
    # 把第 0 局改成玉东，并重算 dataset
    path = data / "paipu_list.csv"
    rows = list(csv.DictReader(path.open(encoding="utf-8-sig", newline="")))
    rows[0]["room"] = "Jade East"
    _write(path, FIELDS["paipu_list.csv"], rows)
    from majoul import dataset as ds_mod
    from majoul.config import Settings

    ds_mod.run(Settings.load(data_dir=data, player_name="test", player_id=1), out=target, print_check=False)
    rep = audit.audit(data, target)
    assert rep.ok, rep.errors
