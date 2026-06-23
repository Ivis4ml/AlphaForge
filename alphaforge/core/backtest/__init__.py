"""市场无关回测子系统（migration.html §07：从 A 股 ``mfa/backtest`` 泛化迁移）。

成本模型、IC / 组合指标、固定时点 36 组合、score 赋权组合、动态退出、回归显著性、
容量曲线、alpha/beta 归因。全部为纯函数，只读写传入的 DataFrame / 序列。

结算锚点泛化（核心结构改动）：A 股把 T+1 隐含在 ``next_map`` + 固定卖点。本子系统改为接受
可注入的 ``sell_date_map``（买入交易日 -> 卖出交易日）与可选 ``sell_minute`` 覆盖。两参缺省
回落到 ``next_day_map`` + 各 ``sell_time``，保 A 股口径逐字节不变；美股 T+0 由调用方传
``same_day_map`` + 收盘 ``sell_minute``。结算逻辑由 ``alphaforge.core.settlement`` 提供，
本包不依赖 market / kernel（铁律）。
"""

from __future__ import annotations
