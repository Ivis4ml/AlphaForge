"""时序库层（provider-agnostic 时序存储 + 可选 DuckDB 查询层）。

本子包把真实美股分钟 / 日线数据落入分区 Parquet 存储（``MinuteDB``），并通过
``DbMinuteSource`` 以统一 ``DataSource`` 协议喂给 ``build_panel``。

存储与供应商无关：Alpaca / Polygon / Alpha Vantage / mock 等任意来源写入同一库，
``source`` 列记录来源、``raw_hash`` 列做内容寻址去重（不变量 III：禁止后到值静默覆盖）。

模块：
- ``minute_db.MinuteDB``：分区 Parquet 分钟 / 日线存储，含可续传 ingest 日志、公司行动、
  上市状态表，以及可选 DuckDB SQL 查询层（``import duckdb`` 失败时退化为 pandas）。
- ``source.DbMinuteSource``：``DataSource`` 实现，读取委托给 ``MinuteDB``。
"""

from __future__ import annotations

from alphaforge.providers.db.minute_db import MinuteDB
from alphaforge.providers.db.source import DbMinuteSource

__all__ = ["MinuteDB", "DbMinuteSource"]
