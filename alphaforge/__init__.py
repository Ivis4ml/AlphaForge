"""AlphaForge · Trading Codex Plus.

四层架构（依赖单向向下，core 永不依赖任何上层）：

- ``core/``      市场无关纯函数研究底座（factors / backtest / governance / state / report）。
- ``market/``    市场适配层（MarketSpec 协议族 + us_equity / cn_ashare 双实现）。
- ``options/``   期权并行子系统（依赖 core + market）。
- ``providers/`` 统一数据源层（合成 / 爬虫 / MCP 同一抽象 + PIT + 内容寻址缓存）。
- ``kernel/``    平台运行时（自主 loop engineer / 治理护栏拦截器 / LLM / Skills / MCP / 事件流）。
- ``apps/``      CLI + HTTP server + GUI。

源自 A 股 ``minute_factor_agent`` 的迁移；详见 ``docs/migration.html``。
"""

__version__ = "0.1.0"
