"""HTTP server 测试（apps/server.serve）。

在 daemon 线程上启动服务（阻塞式 serve_forever，线程随进程退出），GET 四个只读端点：
- /api/health   -> ok True
- /api/config   -> 含 market_id
- /api/skills   -> 12 项列表
- /api/toolkit  -> 含 tools 列表
"""

from __future__ import annotations

import json
import threading
import time
import urllib.request

from alphaforge.apps.server import serve

_PORT = 8793
_BASE = f"http://127.0.0.1:{_PORT}"


def _get(path: str):
    with urllib.request.urlopen(_BASE + path, timeout=5) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _wait_ready(timeout: float = 8.0) -> None:
    """轮询 /api/health 直到服务就绪（避免固定 sleep 偶发竞态）。"""
    deadline = time.time() + timeout
    last_exc: Exception | None = None
    while time.time() < deadline:
        try:
            if _get("/api/health").get("ok") is True:
                return
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
        time.sleep(0.1)
    raise AssertionError(f"服务在 {timeout}s 内未就绪：{last_exc}")


def test_server_endpoints():
    thread = threading.Thread(target=serve, kwargs={"port": _PORT}, daemon=True)
    thread.start()
    time.sleep(1.0)
    _wait_ready()

    health = _get("/api/health")
    assert health["ok"] is True

    config = _get("/api/config")
    # 服务端为原 mfa server 的忠实移植，/api/config 返回 caliber_version/benchmark/models 等
    # （供继承的 React GUI 消费），不含 market_id。
    assert "caliber_version" in config and "benchmark" in config and "models" in config

    skills = _get("/api/skills")
    assert isinstance(skills, list)
    assert len(skills) == 12

    toolkit = _get("/api/toolkit")
    assert "tools" in toolkit
    assert isinstance(toolkit["tools"], list)
    # daemon 线程随进程退出，无需显式停止。
