"""market-agnostic 纯函数研究底座。

铁律：本包不得 import 任何上层（kernel / providers / market / options / apps），
也不得引入 LLM / 网络 / MCP / subprocess 副作用。只读写传入的 DataFrame，
保证可离线单元测试、可逐字节回放。由 import-linter 机械验证（见 pyproject.toml）。
"""
