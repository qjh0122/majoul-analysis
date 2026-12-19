"""隐私守卫：防止真实账号 ID、昵称、密钥或私有数据文件被提交进公开仓库。

黑名单不入库，运行时从本地 .env、data/ 目录名、web/data/index.json 动态收集：
- 本机跑 pytest 或 git commit（pre-commit hook）时强制扫描全部已跟踪与暂存文件；
- GitHub CI 干净仓库无本地私有数据时自动跳过敏感词扫描，但仍检查私有文件未被跟踪。
"""

from __future__ import annotations

import csv
import json
import re
import subprocess
from pathlib import Path

import pytest

from majoul.config import DATA_ROOT, ENV_FILE, ROOT, WEB_DIR, read_dotenv

SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".woff", ".woff2", ".pdf"}
SKIP_PREFIXES = ("web/vendor/",)
IGNORE_NAMES = {"sample", "示例玩家"}
_PAIPU_UUID_RE = re.compile(
    r"\b\d{6}-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)


def _mask(token: str) -> str:
    if len(token) <= 4:
        return token[0] + "*" * (len(token) - 1)
    return f"{token[:2]}***{token[-2:]}"


def _local_secrets() -> set[str]:
    """从本地私有位置收集绝不能出现在仓库跟踪文件里的真实标识。"""
    tokens: set[str] = set()

    dotenv = read_dotenv(ENV_FILE)
    for key in ("SAPK_PLAYER_ID", "SAPK_PLAYER_NAME", "YESCAPTCHA_KEY"):
        val = (dotenv.get(key) or "").strip()
        if val and val.lower() not in IGNORE_NAMES:
            tokens.add(val)

    if DATA_ROOT.exists():
        for child in DATA_ROOT.iterdir():
            if child.is_dir() and child.name.isdigit() and len(child.name) >= 5:
                tokens.add(child.name)

    index_path = WEB_DIR / "data" / "index.json"
    if index_path.exists():
        try:
            entries = json.loads(index_path.read_text(encoding="utf-8")).get("datasets") or []
        except (OSError, ValueError):
            entries = []
        for item in entries:
            sid = str(item.get("sapkId") or "").strip()
            if sid.isdigit() and len(sid) >= 5:
                tokens.add(sid)
            name = str(item.get("name") or "").strip()
            if name and name not in IGNORE_NAMES and len(name) >= 2:
                tokens.add(name)

    # 过滤掉过短的纯 ASCII 词，避免误伤正常代码标识符
    return {t for t in tokens if len(t) >= 4 or any(ord(ch) > 127 for ch in t)}


def _local_paipu_uuids() -> set[str]:
    """从本地私有账号目录收集真实牌谱 UUID（跳过 data/sample/）。"""
    uuids: set[str] = set()
    if not DATA_ROOT.exists():
        return uuids
    for child in DATA_ROOT.iterdir():
        if not (child.is_dir() and child.name.isdigit() and len(child.name) >= 5):
            continue
        for csv_path in child.glob("paipu_list*.csv"):
            try:
                with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
                    for row in csv.DictReader(handle):
                        uid = (row.get("uuid") or "").strip().lower()
                        if uid:
                            uuids.add(uid)
            except OSError:
                continue
    return uuids


def _candidate_files() -> list[str]:
    tracked = subprocess.check_output(
        ["git", "ls-files"], cwd=str(ROOT), text=True, encoding="utf-8"
    ).splitlines()
    staged = subprocess.check_output(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        cwd=str(ROOT),
        text=True,
        encoding="utf-8",
    ).splitlines()
    return sorted(set(tracked) | set(staged))


def test_no_private_files_tracked() -> None:
    """私有产物与密钥文件绝不能进入 git 跟踪列表或暂存区。"""
    files = _candidate_files()
    forbidden = [
        f for f in files
        if f in (".env", "report.html", "web/data/index.json", "web/data/default.json")
        or (f.startswith("data/") and f != "data/.gitkeep")
        or (f.startswith("web/data/dataset") and f.endswith(".json"))
        or f.startswith("build/mcp_jobs/")
    ]
    assert not forbidden, f"发现私有文件被跟踪或暂存：{forbidden}"


def test_no_local_secrets_in_tracked_files() -> None:
    """已跟踪与待提交的文本文件中不能出现本地真实账号 ID、昵称或 API Key。"""
    secrets = _local_secrets()
    if not secrets:
        pytest.skip("本地无私有配置/数据，跳过敏感词扫描")

    hits: list[str] = []
    for rel in _candidate_files():
        if rel.startswith(SKIP_PREFIXES):
            continue
        path = ROOT / rel
        if not path.is_file() or path.suffix.lower() in SKIP_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for secret in secrets:
                if secret in line:
                    hits.append(f"{rel}:{lineno} 命中敏感标识 {_mask(secret)}")
    assert not hits, "检测到个人隐私/密钥残留，禁止提交：\n" + "\n".join(hits[:20])


def test_no_local_secrets_in_commit_messages() -> None:
    """当前分支全部提交消息中不能出现本地真实账号 ID、昵称或 API Key。"""
    secrets = _local_secrets()
    if not secrets:
        pytest.skip("本地无私有配置/数据，跳过提交消息扫描")

    raw = subprocess.check_output(
        ["git", "log", "HEAD", "--format=%h%x1f%B%x1e"],
        cwd=str(ROOT),
        text=True,
        encoding="utf-8",
    )
    hits: list[str] = []
    for record in raw.split("\x1e"):
        record = record.strip()
        if not record or "\x1f" not in record:
            continue
        sha, body = record.split("\x1f", 1)
        for secret in secrets:
            if secret in body:
                hits.append(f"commit {sha} 提交消息命中敏感标识 {_mask(secret)}")
    assert not hits, "检测到提交消息含个人隐私/密钥残留：\n" + "\n".join(hits[:20])


def test_no_local_paipu_uuids_in_tracked_files() -> None:
    """已跟踪与待提交文件中不能出现本地私有账号的真实牌谱 UUID。"""
    real_uuids = _local_paipu_uuids()
    if not real_uuids:
        pytest.skip("本地无私有牌谱清单，跳过牌谱 UUID 扫描")

    hits: list[str] = []
    for rel in _candidate_files():
        if rel.startswith(SKIP_PREFIXES):
            continue
        path = ROOT / rel
        if not path.is_file() or path.suffix.lower() in SKIP_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for match in _PAIPU_UUID_RE.findall(line):
                if match.lower() in real_uuids:
                    hits.append(f"{rel}:{lineno} 命中真实牌谱 UUID {_mask(match)}")
    assert not hits, "检测到真实牌谱 UUID 残留，禁止提交：\n" + "\n".join(hits[:20])
