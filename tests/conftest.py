"""pytest 会话级配置与共享 fixture。

约束：
- 必须在任何 alphaforge 子模块导入前设置 ``ALPHAFORGE_LLM_MODE=replay``，使 LLM 走确定性回放，
  整个测试套件离线可复现、无外部网络。
- 过滤 scipy 的 ConstantInputWarning：合成数据的部分截面是常数（如恒定的基准列），其相关 / 标准化
  在数学上是良性退化，不应让测试因警告失败。RuntimeWarning（如全 NaN 切片）同理过滤。

共享 fixture：
- ``cfg``：会话级 AppConfig（``alphaforge.config.load_config()``）。
- ``panel``：会话级市场无关 PIT 面板（``build_panel(cfg, '2025-03-03', '2025-03-28')[0]``），构建一次后缓存。
"""

from __future__ import annotations

import os
import warnings

# 关键：在导入 alphaforge 任何子模块前固定为 replay 模式（kernel.llm 读取此环境变量）。
os.environ["ALPHAFORGE_LLM_MODE"] = "replay"

import pytest  # noqa: E402

# scipy 在常数输入截面上发 ConstantInputWarning（合成数据良性退化），统一忽略。
try:
    from scipy.stats import ConstantInputWarning

    warnings.filterwarnings("ignore", category=ConstantInputWarning)
except Exception:  # pragma: no cover - 老版本 scipy 无此告警类
    pass
warnings.filterwarnings("ignore", category=RuntimeWarning)


@pytest.fixture(scope="session")
def cfg():
    """会话级运行配置。"""
    from alphaforge.config import load_config

    return load_config()


@pytest.fixture(scope="session")
def panel(cfg):
    """会话级市场无关面板（构建一次，跨测试复用）。"""
    from alphaforge.providers.data.panel import build_panel

    pnl, _meta = build_panel(cfg, "2025-03-03", "2025-03-28")
    return pnl
