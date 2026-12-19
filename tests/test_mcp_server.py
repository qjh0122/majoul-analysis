"""MCP 服务单元测试（全部使用临时合成夹具，不含任何真实账号或密钥）。"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from majoul import mcp_server


def _build_fixture(tmp_path: Path) -> mcp_server.PrimaryContext:
    web_dir = tmp_path / "web"
    web_data = web_dir / "data"
    web_data.mkdir(parents=True)
    data_root = tmp_path / "data"
    player_dir = data_root / "900001"
    player_dir.mkdir(parents=True)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "SAPK_PLAYER_ID=900001\nSAPK_PLAYER_NAME=合成测试号\nYESCAPTCHA_KEY=secret_test_key_123456\n",
        encoding="utf-8",
    )

    (web_data / "default.json").write_text(
        json.dumps({"4p": "dataset-900001.json", "3p": "dataset-3p-900001.json"}),
        encoding="utf-8",
    )

    games_4p = [
        {
            "uuid": "g-003",
            "startTime": "2026-12-18T20:00:00",
            "room": "Jade",
            "rank": 4,
            "scoreDelta": -32000,
            "rating": 82.5,
            "matchRate": 76.0,
            "matches": 76,
            "total": 100,
            "kyoku": 10,
            "agari": 1,
            "tsumo": 0,
            "houjuu": 3,
            "ryukyoku": 2,
            "reach": 2,
            "furo": 3,
            "furoHands": 2,
            "winPts": 3900,
            "dealPts": 24000,
            "reachAgari": 1,
            "reachHoujuu": 1,
            "furoAgari": 0,
            "furoHoujuu": 1,
            "dan": "Ms1",
            "pt": -180,
            "decisions": [],
            "junme": [[3, 10, 1], [9, 10, 3], [14, 5, 2]],
            "skills": {
                "heqie": [60, 48, 0.9],
                "furo": [15, 11, 0.4],
                "riichi": [10, 8, 0.3],
                "defense": [15, 9, 1.5],
            },
            "paipuUrl": "https://example.invalid/paipu/g-003",
            "reportUrl": "https://example.invalid/report/g-003",
        },
        {
            "uuid": "g-002",
            "startTime": "2026-12-10T18:00:00",
            "room": "Jade East",
            "rank": 1,
            "scoreDelta": 24000,
            "rating": 91.2,
            "matchRate": 85.0,
            "matches": 42,
            "total": 50,
            "kyoku": 5,
            "agari": 2,
            "tsumo": 1,
            "houjuu": 0,
            "ryukyoku": 1,
            "reach": 1,
            "furo": 1,
            "furoHands": 1,
            "winPts": 16000,
            "dealPts": 0,
            "reachAgari": 1,
            "reachHoujuu": 0,
            "furoAgari": 1,
            "furoHoujuu": 0,
            "dan": "Ms1",
            "pt": 90,
            "decisions": [],
            "junme": [[4, 8, 0], [10, 6, 1]],
            "skills": {
                "heqie": [30, 26, 0.3],
                "furo": [8, 7, 0.1],
                "riichi": [6, 5, 0.1],
                "defense": [6, 4, 0.2],
            },
            "paipuUrl": "https://example.invalid/paipu/g-002",
            "reportUrl": "https://example.invalid/report/g-002",
        },
        {
            "uuid": "g-001",
            "startTime": "2026-11-20T15:00:00",
            "room": "Gold",
            "rank": 2,
            "scoreDelta": 8000,
            "rating": 88.0,
            "matchRate": 80.0,
            "matches": 80,
            "total": 100,
            "kyoku": 8,
            "agari": 2,
            "tsumo": 1,
            "houjuu": 1,
            "ryukyoku": 1,
            "reach": 2,
            "furo": 2,
            "furoHands": 2,
            "winPts": 12000,
            "dealPts": 3900,
            "reachAgari": 1,
            "reachHoujuu": 0,
            "furoAgari": 1,
            "furoHoujuu": 1,
            "dan": "Ex3",
            "pt": 45,
            "decisions": [],
            "junme": [[2, 10, 1], [11, 10, 1]],
            "skills": {
                "heqie": [50, 42, 0.5],
                "furo": [20, 16, 0.2],
                "riichi": [15, 12, 0.2],
                "defense": [15, 10, 0.4],
            },
            "paipuUrl": "https://example.invalid/paipu/g-001",
            "reportUrl": "https://example.invalid/report/g-001",
        },
    ]

    ds4 = {
        "schemaVersion": "1.3",
        "player": {"name": "合成测试号", "sapkId": 900001},
        "rooms": {"Jade": "玉之间", "Jade East": "玉之间（东）", "Gold": "金之间"},
        "rankPoints": {"latestDan": "Ms1", "latestDanLabel": "雀圣1", "mainRoom": "Jade", "stable": {}},
        "importedAt": "2026-12-19T00:00:00",
        "stats": {
            "total": 3,
            "analyzed": 3,
            "firstGame": "2026-11-20T15:00:00",
            "lastGame": "2026-12-18T20:00:00",
        },
        "games": games_4p,
    }
    (web_data / "dataset-900001.json").write_text(json.dumps(ds4, ensure_ascii=False), encoding="utf-8")

    # 写入 5 条全量偏离（验证不受 dataset Top 3 截断）
    dec_path = player_dir / "mortal_decisions.csv"
    with dec_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "uuid", "kyoku", "honba", "junme", "tehai",
                "actual", "expected", "confidence", "q_loss", "kind", "shanten",
            ],
        )
        writer.writeheader()
        for idx, (kind, qloss, jm) in enumerate(
            [
                ("defense", 0.62, 14),
                ("heqie", 0.45, 9),
                ("furo", 0.33, 8),
                ("riichi", 0.28, 7),
                ("defense", 0.19, 13),
            ],
            1,
        ):
            writer.writerow(
                {
                    "uuid": "g-003",
                    "kyoku": f"东{idx}局",
                    "honba": 0,
                    "junme": jm,
                    "tehai": "1m2m3m",
                    "actual": "打 5p",
                    "expected": "打 9p",
                    "confidence": 0.9,
                    "q_loss": qloss,
                    "kind": kind,
                    "shanten": 1,
                }
            )

    return mcp_server.resolve_primary_context(
        web_dir=web_dir, data_root=data_root, env_file=env_file
    )


def test_resolve_primary_and_filters(tmp_path: Path) -> None:
    ctx = _build_fixture(tmp_path)
    assert ctx.player_id == 900001
    assert ctx.player_name == "合成测试号"

    # 按时间范围 + 房间 + 顺位组合筛选
    ov = mcp_server.impl_get_overview(
        ctx, date_from="2026-12-01", rooms=["玉之间"], ranks=[4]
    )
    assert ov["matched_games"] == 1
    assert ov["summary"]["avg_rank"] == 4.0
    assert ov["summary"]["median_rating"] == 82.5

    # 按东场快捷词筛选
    q_east = mcp_server.impl_query_games(ctx, rooms=["east"])
    assert q_east["matched_games"] == 1
    assert q_east["games"][0]["uuid"] == "g-002"

    # 按 last_n_games 截断
    ov_last2 = mcp_server.impl_get_overview(ctx, last_n_games=2)
    assert ov_last2["matched_games"] == 2


def test_full_decisions_and_blunders_and_diagnosis(tmp_path: Path) -> None:
    ctx = _build_fixture(tmp_path)

    # 验证单局复盘读取全量 5 条（非网页 3 条截断）
    rev = mcp_server.impl_get_game_review(ctx, uuid="latest")
    assert rev["game"]["uuid"] == "g-003"
    assert rev["total_deviations"] == 5
    assert rev["deviations"][0]["qLoss"] == 0.62

    # 恶手榜按顺位 + 决策类型 + 巡目过滤
    bl = mcp_server.impl_get_top_blunders(
        ctx, ranks=[4], kinds=["defense"], junme_min=13
    )
    assert bl["total_matching_deviations"] == 2
    assert all(b["kind"] == "defense" for b in bl["blunders"])

    # 四维诊断应标出防守为短板
    diag = mcp_server.impl_get_diagnosis(ctx, rooms=["玉之间"])
    assert diag["weakest_dimension"]["kind"] == "defense"
    assert diag["junme_deviation"]["late_13_plus"]["deviations"] == 2


def test_sync_diagnostics_and_redaction(tmp_path: Path) -> None:
    ctx = _build_fixture(tmp_path)
    raw = "key=secret_test_key_123456 ERROR_ZERO_BALANCE"
    redacted = mcp_server.redact_secrets(raw, env_file=ctx.env_file)
    assert "secret_test_key_123456" not in redacted
    assert "[REDACTED_KEY]" in redacted

    log = (
        "==== [1/6] 抓取牌谱清单 ====\n"
        "==== [2/6] 跑 Mortal 评分 ====\n"
        "第 2/3 轮重试\n"
        "CaptchaError: ERROR_ZERO_BALANCE\n"
    )
    diag = mcp_server.diagnose_sync_log(log, exit_code=2, missing_count=3)
    assert diag["status"] == "completed_with_warnings"
    assert diag["step_index"] == 2
    assert diag["step_total"] == 6
    assert diag["retry_round"] == 2
    cats = {i["category"] for i in diag["issues"]}
    assert {"captcha_balance", "captcha_failed", "partial_missing"} <= cats

    # UUID 含 403/429 子串不应误报 rate_limit；真实 HTTP 403 才应命中
    uuid_log = "[1/5] 260101-00000000-0000-4036-0000-000000000000 Jade 2位\n全部对局已分析完成。\n"
    diag_clean = mcp_server.diagnose_sync_log(uuid_log, exit_code=0, missing_count=0)
    assert "rate_limit" not in {i["category"] for i in diag_clean["issues"]}

    real_403_log = "⚠ 提交后页面返回 HTTP 403，等待 2.5s 自动刷新 (1/2)\n"
    diag_403 = mcp_server.diagnose_sync_log(real_403_log, exit_code=0, missing_count=0)
    assert "rate_limit" in {i["category"] for i in diag_403["issues"]}


def test_create_server_registers_nine_tools() -> None:
    pytest.importorskip("mcp")
    server = mcp_server.create_server()
    assert server is not None
    expected_fields = {
        "get_status": "formatted_summary",
        "get_overview": "formatted_card",
        "query_games": "formatted_table",
        "get_game_review": "formatted_card",
        "get_top_blunders": "formatted_list",
        "get_diagnosis": "formatted_card",
        "preview_sync": "formatted_summary",
        "start_sync": "formatted_summary",
        "get_sync_status": "formatted_status",
    }
    tool_mgr = getattr(server, "_tool_manager", None)
    if tool_mgr is not None and hasattr(tool_mgr, "list_tools"):
        tools = {t.name: t.description or "" for t in tool_mgr.list_tools()}
        assert set(tools) == set(expected_fields)
        for name, field in expected_fields.items():
            assert "展示规范" in tools[name], f"{name} missing 展示规范"
            assert field in tools[name], f"{name} missing {field}"
            assert len(tools[name]) <= 220, f"{name} description too long ({len(tools[name])})"


def test_v2_formatted_outputs_and_new_fields(tmp_path: Path) -> None:
    ctx = _build_fixture(tmp_path)

    # 1. get_status：含 formatted_summary（位于首键）、meta、yescaptcha_configured、report_html
    st = mcp_server.impl_get_status(ctx)
    assert next(iter(st)) == "formatted_summary"
    assert st["meta"]["schema_version"] == mcp_server.MCP_SCHEMA_VERSION
    assert st["yescaptcha_configured"] is True
    assert "report_html" in st
    assert "【主号状态】" in st["formatted_summary"]

    # 2. get_overview：含 recent_form、style_tags、meta（小样本提示）、formatted_card（位于首键）
    ov = mcp_server.impl_get_overview(ctx)
    assert next(iter(ov)) == "formatted_card"
    assert ov["recent_form"]["recent_ranks"] == [4, 1, 2]
    assert ov["recent_form"]["recent_ranks_str"] == "[412]"
    assert ov["meta"]["sample_warning"] is not None
    assert "最近战绩: [412]" in ov["formatted_card"]
    assert isinstance(ov["style_tags"], list)

    # 3. query_games：支持 last_n_games、slice_summary 与 formatted_table（位于首键）
    qg = mcp_server.impl_query_games(ctx, last_n_games=2)
    assert next(iter(qg)) == "formatted_table"
    assert qg["matched_games"] == 2
    assert qg["slice_summary"]["matched_games"] == 2
    assert "| 时间 |" in qg["formatted_table"]

    # 4. get_game_review：skills 归一化为结构化对象、含 deviation_by_kind 与 formatted_card（位于首键）
    rev = mcp_server.impl_get_game_review(ctx, uuid="latest")
    assert next(iter(rev)) == "formatted_card"
    assert isinstance(rev["game"]["skills"]["defense"], dict)
    assert rev["game"]["skills"]["defense"]["label"] == "防守"
    assert rev["game"]["kyoku"] == 10
    assert rev["deviation_by_kind"]["defense"]["count"] == 2
    assert "【单局复盘】" in rev["formatted_card"]

    # 5. get_top_blunders：支持 min_q_loss、含 distribution 与 formatted_list（位于首键）
    bl = mcp_server.impl_get_top_blunders(ctx, min_q_loss=0.4)
    assert next(iter(bl)) == "formatted_list"
    assert bl["total_matching_deviations"] == 2
    assert all(b["qLoss"] >= 0.4 for b in bl["blunders"])
    assert bl["distribution"]["total_q_loss"] > 0
    assert "【全局恶手榜】" in bl["formatted_list"]

    # 6. get_diagnosis：默认不附 selfcheck，含 q_loss_share_pct、findings、formatted_card（位于首键）
    diag_default = mcp_server.impl_get_diagnosis(ctx, rooms=["玉之间"])
    assert next(iter(diag_default)) == "formatted_card"
    assert diag_default["selfcheck"] is None
    assert diag_default["skills"]["defense"]["q_loss_share_pct"] is not None
    assert len(diag_default["findings"]) >= 1
    assert "【四维诊断】" in diag_default["formatted_card"]

    diag_full = mcp_server.impl_get_diagnosis(ctx, rooms=["玉之间"], include_selfcheck=True)
    assert diag_full["selfcheck"] is not None

    # 7. get_sync_status 未命中分支也返回首键 formatted_status
    missing_sync = mcp_server.impl_get_sync_status(ctx, job_id="sync-nonexistent-999999")
    assert next(iter(missing_sync)) == "formatted_status"
    assert missing_sync["found"] is False

    # 8. diagnose_sync_log 提取 effective_workers
    d_w = mcp_server.diagnose_sync_log("==== [2/6] 跑 Mortal 评分 ====\n动态并发 3 进程\n", None, 5)
    assert d_w["effective_workers"] == 3


def test_formatting_polish_kyoku_decimals_ts_and_truncation(tmp_path: Path) -> None:
    # 1. 0-based kyoku 映射（含本场与已可读中文透传）
    assert mcp_server._format_kyoku(0) == "东1局"
    assert mcp_server._format_kyoku("3") == "东4局"
    assert mcp_server._format_kyoku(4) == "南1局"
    assert mcp_server._format_kyoku("7") == "南4局"
    assert mcp_server._format_kyoku(8) == "西1局"
    assert mcp_server._format_kyoku("4", 2) == "南1局2本场"
    assert mcp_server._format_kyoku("东2局", 0) == "东2局"
    assert mcp_server._format_kyoku("东2局", 1) == "东2局1本场"

    ctx = _build_fixture(tmp_path)

    # 2. get_status 时间戳去 T 且截到分钟
    st = mcp_server.impl_get_status(ctx)
    assert "2026-12-18 20:00" in st["formatted_summary"]
    assert "2026-12-18T20:00" not in st["formatted_summary"]

    # 3. 固定小数位（均顺 3 位、胜率/Rating 2 位、均损 4 位）
    ov4 = mcp_server.impl_get_overview(ctx, ranks=[4])
    assert "(均顺 4.000)" in ov4["formatted_card"]
    assert "Rating 中位: 82.50 (一致率 76.00%)" in ov4["formatted_card"]

    diag = mcp_server.impl_get_diagnosis(ctx, rooms=["玉之间"])
    assert "中位 Rating 82.50" in diag["formatted_card"]
    assert "均损 0.1000" in diag["formatted_card"]

    # 4. get_game_review 超过 10 手给出截断提示 + 0-based 局名映射
    dec_path = ctx.data_dir / "mortal_decisions.csv"
    with dec_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "uuid", "kyoku", "honba", "junme", "tehai",
                "actual", "expected", "confidence", "q_loss", "kind", "shanten",
            ],
        )
        writer.writeheader()
        for i in range(12):
            writer.writerow(
                {
                    "uuid": "g-003",
                    "kyoku": str(i % 8),
                    "honba": 1 if i == 0 else 0,
                    "junme": 2 + i,
                    "tehai": "1m2m3m",
                    "actual": "打 5p",
                    "expected": "打 9p",
                    "confidence": 0.9,
                    "q_loss": round(1.5 - i * 0.05, 3),
                    "kind": "heqie",
                    "shanten": 2,
                }
            )
    rev = mcp_server.impl_get_game_review(ctx, uuid="g-003")
    assert "Rating 82.50 | 一致率 76.00%" in rev["formatted_card"]
    assert "东1局1本场 2巡" in rev["formatted_card"]
    assert "南1局 6巡" in rev["formatted_card"]
    assert "…其余 2 手略（详见 deviations）" in rev["formatted_card"]

    bl = mcp_server.impl_get_top_blunders(ctx, limit=5)
    assert "东1局1本场 2巡" in bl["formatted_list"]
    assert "南1局 6巡" in bl["formatted_list"]
