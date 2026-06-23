"""MCP 主客双向接入子系统（migration.html §05）。

主轴：外部 MCP 是数据与工具的**来源**，诚实 / PIT / 治理铁律是任何连接器都不能改写的**底座**。

- 作为 **host**（:mod:`host`）：消费外部 MCP server（Alpha Vantage / Wolfram）作为数据源。
  所有 endpoint 先经三道强制变换（PIT 标注切片 / 复权本地化 / live 隔离）再决定能否进面板；
  提供 :meth:`McpHost.mcp_call`，供 :mod:`alphaforge.providers.mcp_host` 的 ``McpDataSource`` 注入消费。
- 作为 **server**（:mod:`server`）：按最小特权把受治理能力暴露给 Claude Desktop / Codex。
- **暴露策略**（:mod:`exposure_policy`）：三级分级（只读 / 受治理任务 / 永不暴露），永不暴露级为
  结构性否定清单（holdout 不可达、门控不可放宽、TrialCounter 不可旁路、封闭段不可单独评估）。

离线安全：导入与实例化均不需要网络，也不需要 ``mcp`` python 包（可选依赖，缺失时降级为
tool_manifest() + 本地 dispatch）。
"""

from __future__ import annotations

from alphaforge.kernel.mcp.exposure_policy import ExposurePolicy, Tier
from alphaforge.kernel.mcp.host import McpHost
from alphaforge.kernel.mcp.server import AlphaForgeMcpServer

__all__ = ["ExposurePolicy", "Tier", "McpHost", "AlphaForgeMcpServer"]
