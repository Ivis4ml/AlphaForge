"""市场无关通用工具：日志、随机种子、安全除法、JSON IO、浮点清洗。

迁移自 A 股 ``mfa/utils.py``，剔除其中市场专有的涨跌停价（``limit_prices`` /
``limit_ratio_for`` 迁入 ``market/`` 的 CorporateAction / Tradability 实现）。
"""

from __future__ import annotations

import json
import logging
import os
import random
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

_LOGGERS: dict[str, logging.Logger] = {}


def get_logger(name: str = "alphaforge") -> logging.Logger:
    if name in _LOGGERS:
        return _LOGGERS[name]
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s", "%H:%M:%S"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    _LOGGERS[name] = logger
    return logger


def set_seed(seed: int) -> None:
    """固定随机种子，保证可复现。"""
    random.seed(seed)
    np.random.seed(seed % (2**32))
    os.environ["PYTHONHASHSEED"] = str(seed)


def safe_div(numer: pd.Series | np.ndarray, denom: pd.Series | np.ndarray, eps: float = 1e-12):
    """除法，分母为 0 / NaN 时返回 NaN，避免 inf 污染因子。"""
    denom_arr = np.asarray(denom, dtype="float64")
    safe = np.where(np.abs(denom_arr) < eps, np.nan, denom_arr)
    out = np.asarray(numer, dtype="float64") / safe
    if isinstance(numer, pd.Series):
        return pd.Series(out, index=numer.index)
    return out


def write_json(path: str | Path, obj: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, default=_json_default)


def read_json(path: str | Path) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _json_default(o: Any) -> Any:
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return None if np.isnan(o) else float(o)
    if isinstance(o, (np.bool_,)):
        return bool(o)
    if isinstance(o, (np.ndarray,)):
        return o.tolist()
    if isinstance(o, (pd.Timestamp,)):
        return o.strftime("%Y-%m-%d")
    if isinstance(o, Decimal):
        return float(o)
    raise TypeError(f"not serializable: {type(o)}")


def clean_floats(obj: Any) -> Any:
    """递归把 NaN / inf 转成 None，便于 JSON 与前端消费。"""
    if isinstance(obj, dict):
        return {k: clean_floats(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean_floats(v) for v in obj]
    if isinstance(obj, float):
        return None if (np.isnan(obj) or np.isinf(obj)) else obj
    return obj


def content_hash(*parts: Any) -> str:
    """内容寻址哈希（migration.html 不变量 III）：对任意可序列化部件做稳定 sha1。

    用于因子 DSL 规范化 id、缓存键、sealed-once 一次性消费记录键等。纯函数、无副作用。
    """
    import hashlib

    payload = json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()
