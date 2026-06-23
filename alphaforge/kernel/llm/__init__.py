"""LLM 客户端子包（双轨缓存 + 封闭 ``claude -p`` 运行器）。

对外仅暴露窄接口：调用方通过 :func:`complete` 取模型文本，通过 :func:`available`
判断某 provider 是否可用，通过 :func:`get_llm_mode` / :func:`set_llm_mode` 切换
explore / replay / auto 三种双轨模式，通过 :func:`cache_stats` 观测命中统计。
"""

from __future__ import annotations

from alphaforge.kernel.llm.client import (
    available,
    cache_stats,
    complete,
    get_llm_mode,
    parse_specs,
    set_llm_mode,
)

__all__ = ["complete", "available", "get_llm_mode", "set_llm_mode", "cache_stats", "parse_specs"]
