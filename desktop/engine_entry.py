"""PyInstaller 打包入口：启动 AlphaForge 引擎 HTTP 服务，供 Electron 壳 spawn。

打包后这是一个不依赖系统 Python 的二进制（内置 numpy/pandas/scipy/pyarrow + alphaforge 全包
+ apps/gui 静态资源 + configs/default.toml）。运行产物（runs/ 与 .cache/）写到可写工作区
（默认 ~/AlphaForge，可由 ALPHAFORGE_HOME 覆盖）。端口由 ALPHAFORGE_PORT 给出（Electron 壳分配）。
"""

import os
import sys


def _port() -> int:
    if os.environ.get("ALPHAFORGE_PORT"):
        return int(os.environ["ALPHAFORGE_PORT"])
    if "--port" in sys.argv:
        return int(sys.argv[sys.argv.index("--port") + 1])
    return 8787


if __name__ == "__main__":
    from alphaforge.apps.server import serve

    serve(port=_port())
