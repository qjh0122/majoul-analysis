"""小工具：JSON 安全的数值转换。"""

from __future__ import annotations

import math


def num(value, nd: int = 2):
    """转成可 JSON 序列化的数字；NaN / inf / None 一律为 None。"""
    if value is None:
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(f):
        return None
    return round(f, nd)


def clean(obj):
    """递归清理 numpy 标量与 inf，供 json.dumps 直接使用。"""
    if isinstance(obj, dict):
        return {k: clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, int):
        return obj
    if isinstance(obj, float):
        return num(obj)
    return obj
