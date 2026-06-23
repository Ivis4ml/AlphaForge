"""MCP HOST：消费外部 MCP server 作为数据源（migration.html §05 作为 host 的三道强制变换）。

平台作为 MCP **host** 连接外部 server（Alpha Vantage 主力 / Wolfram 计算核对）。本模块提供：

- :meth:`McpHost.mcp_call` —— 统一的 ``(server, endpoint, params) -> dict | None`` 调用入口，供
  :mod:`alphaforge.providers.mcp_host` 的 ``McpDataSource`` 子类注入消费。离线（无实时 server /
  无 ``mcp`` 包 / 无密钥）时返回 ``None`` 并记 DATA_GAP，**绝不抛出、绝不崩溃**。
- 三道强制变换（:meth:`apply_host_transforms`），任何 MCP 数据进面板前必经：
    1. **PIT 时间戳标注与切片**：每条记录附 ``event_time`` / ``available_time``，按
       ``available_time <= as_of`` 过滤。
    2. **复权口径本地化**：标注 ``adjusted=false`` + 本地复权说明，丢弃供应商隐含前视的 adjusted 列。
    3. **live-only 结构隔离**：``pit_class=live`` 的数据写 ``runs/<id>/live/``、剔出回测面板，
       replay 不可重算。
- :meth:`attach_av` —— 接入一个 ``AlphaVantageSource``（无密钥时离线）。

依赖约束（migration.html 铁律）：kernel 可 import providers（host 适配器）；为遵循 kernel 不在模块顶
import providers 的惯例，provider 适配器在方法内函数级 import。可选的 ``mcp`` python 包以 try/except
保护，缺失时降级为离线。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Optional

from alphaforge.config import PROJECT_ROOT
from alphaforge.core.utils import get_logger

log = get_logger("alphaforge.kernel.mcp.host")

RUNS_DIR = PROJECT_ROOT / "runs"

# 可选 mcp python 包：缺失不影响导入/实例化（离线降级）。
try:  # pragma: no cover - 取决于环境是否装了 mcp 包
    import mcp as _mcp  # type: ignore  # noqa: F401

    HAS_MCP_PKG = True
except Exception:  # noqa: BLE001
    _mcp = None  # type: ignore
    HAS_MCP_PKG = False


# 已知外部 MCP server 注册（kind → 元信息）。endpoints 由各 provider 适配器解释。
KNOWN_SERVERS: dict[str, dict[str, Any]] = {
    "alpha_vantage": {
        "role": "data_source",
        "note": "美股历史回测主力：历史深、PIT 参数友好。按 PIT 类别分流入面板（migration.html §05）。",
        "key_required": "partial",  # 免费档约 25 req/day；1min full / 期权 / 实时为付费
    },
    "wolfram": {
        "role": "calc",
        "note": "BS / 希腊有限差分等独立第二轨计算核对；只校验不入面板，差异超阈标 DATA_GAP 交 advisor。",
        "key_required": "no",
    },
}


class McpHost:
    """MCP host：管理对外部 MCP server 的连接，提供离线安全的 :meth:`mcp_call` 与三道强制变换。

    离线优先：无 ``mcp`` 包 / 无实时连接 / 无密钥时，:meth:`mcp_call` 返回 ``None`` 并记 DATA_GAP；
    实例化与导入不发起任何网络调用。

    Args:
        runs_dir: live-only 数据隔离根目录（``runs/<id>/live/`` 的 ``runs`` 部分）；默认项目 runs/。
    """

    def __init__(self, runs_dir: str | Path | None = None) -> None:
        self.runs_dir = Path(runs_dir) if runs_dir is not None else RUNS_DIR
        # server kind -> 一个低层调用器 Callable[[endpoint, params], dict]；离线时为空。
        self._callers: dict[str, Callable[[str, dict], dict]] = {}
        # provider 适配器缓存（如 AlphaVantageSource），延迟接入。
        self._av: Any = None
        self.last_gap: Optional[dict] = None
        self.has_mcp_pkg = HAS_MCP_PKG

    # ------------------------------------------------------------------
    # 连接管理
    # ------------------------------------------------------------------
    def register_server(self, server: str, caller: Callable[[str, dict], dict]) -> None:
        """登记一个外部 MCP server 的低层调用器。

        ``caller(endpoint, params) -> dict``。一般由真实 MCP 客户端 / 测试桩注入。未登记的 server
        视为离线（:meth:`mcp_call` 返回 None）。
        """
        self._callers[server] = caller
        log.info("MCP host 接入 server：%s", server)

    def online(self, server: str | None = None) -> bool:
        """是否有可用调用通道。给定 ``server`` 时判该 server；否则判是否有任一 server 在线。"""
        if server is not None:
            return server in self._callers
        return bool(self._callers)

    # ------------------------------------------------------------------
    # 统一调用入口（离线安全）
    # ------------------------------------------------------------------
    def mcp_call(self, server: str, endpoint: str, params: dict) -> Optional[dict]:
        """对某外部 MCP server 的某 endpoint 发起调用。

        这是 providers 的 ``McpDataSource`` 注入消费的回调（经 :meth:`av_call` 适配为
        ``(endpoint, params)`` 两参形式）。离线 / 调用失败 / 返回非 dict → 返回 ``None`` 并记
        DATA_GAP，**绝不抛出**。

        Args:
            server: 目标 server kind（如 ``"alpha_vantage"`` / ``"wolfram"``）。
            endpoint: endpoint 名（如 ``"TIME_SERIES_DAILY"``）。
            params: endpoint 参数字典。

        Returns:
            响应 dict，或 ``None``（离线 / 失败 / 非法响应）。
        """
        caller = self._callers.get(server)
        if caller is None:
            note = (
                f"MCP host 离线：server '{server}' 未接入实时连接"
                f"（mcp 包{'可用' if HAS_MCP_PKG else '缺失'}）。返回 None 并标 DATA_GAP，不发起网络调用。"
            )
            self.last_gap = {"status": "DATA_GAP", "server": server, "endpoint": endpoint, "note": note}
            log.info("%s", note)
            return None
        try:
            resp = caller(endpoint, dict(params))
        except Exception as exc:  # noqa: BLE001 调用失败降级，不打断主流程
            self.last_gap = {"status": "DATA_GAP", "server": server, "endpoint": endpoint,
                             "note": f"MCP 调用失败：{exc}"}
            log.warning("MCP 调用失败 %s/%s：%s（标 DATA_GAP）", server, endpoint, exc)
            return None
        if not isinstance(resp, dict):
            self.last_gap = {"status": "DATA_GAP", "server": server, "endpoint": endpoint,
                             "note": f"返回非 dict（{type(resp).__name__}），标 DATA_GAP"}
            log.warning("MCP %s/%s 返回非 dict，标 DATA_GAP", server, endpoint)
            return None
        return resp

    def av_call(self, endpoint: str, params: dict) -> Optional[dict]:
        """把 :meth:`mcp_call` 适配为 ``(endpoint, params)`` 两参形式，专用于 Alpha Vantage server。

        这是注入给 ``AlphaVantageSource(mcp_call=...)`` 的回调签名。
        """
        return self.mcp_call("alpha_vantage", endpoint, params)

    # ------------------------------------------------------------------
    # 接入 Alpha Vantage provider 适配器
    # ------------------------------------------------------------------
    def attach_av(self, api_key: Optional[str] = None) -> Any:
        """接入一个 :class:`AlphaVantageSource`（host 适配器）。

        - ``api_key`` 为空：离线模式。仍构造 source，但其 ``mcp_call`` 注入为 None，所有读取降级为
          空帧 + DATA_GAP（不发起网络调用）。
        - ``api_key`` 非空且 ``mcp`` 包可用：本骨架仍按离线安全处理（不在此发起真实网络调用，真实
          连接由 :meth:`register_server` 注入低层调用器后启用），但记录已具备接入条件。

        provider 适配器在方法内函数级 import（避免 kernel 模块顶层 import providers）。

        Returns:
            构造的 ``AlphaVantageSource`` 实例。
        """
        from alphaforge.providers.mcp_av import AlphaVantageSource

        if api_key and self.online("alpha_vantage"):
            # 已登记真实调用器 + 有密钥：把 host 的 av_call 注入给 source。
            self._av = AlphaVantageSource(mcp_call=self.av_call)
            log.info("Alpha Vantage 接入：在线（已登记调用器 + 提供密钥）。")
        else:
            # 离线：无密钥或无实时连接。source 的读取一律降级 DATA_GAP，绝不抛出。
            self._av = AlphaVantageSource(mcp_call=None)
            reason = "无密钥" if not api_key else "未登记实时调用器"
            log.info("Alpha Vantage 接入：离线（%s），读取降级为 DATA_GAP。", reason)
        return self._av

    @property
    def av(self) -> Any:
        """已接入的 AlphaVantageSource（未接入时为 None）。"""
        return self._av

    # ==================================================================
    # 三道强制变换（任何 MCP 数据进面板前必经；migration.html §05）
    # ==================================================================
    def apply_host_transforms(
        self,
        df,
        *,
        pit_class: str,
        as_of: Optional[str] = None,
        event_time_col: Optional[str] = None,
        available_time_col: Optional[str] = None,
        run_id: Optional[str] = None,
    ):
        """对任意一帧 MCP 数据顺次施加三道强制变换，返回 ``(panel_df, meta)``。

        变换①PIT 标注切片 → 变换②复权本地化 → 变换③live 隔离。三道变换复用
        :class:`~alphaforge.providers.mcp_host.McpDataSource` 的实现（口径单一来源）。

        Args:
            df: 已映射到列契约的 pandas DataFrame。
            pit_class: 该 endpoint 的 PIT 类别（pit-safe | historical | needs-care | live）。
            as_of: PIT 切片时点（ISO）；None 仅标注不切片。
            event_time_col / available_time_col: 充当 event_time / available_time 的源列名。
            run_id: live 数据隔离时用于定位 ``runs/<run_id>/live/``。

        Returns:
            ``(panel_df, meta)``：``panel_df`` 为可入回测面板的帧（live 类别下为空帧）；``meta``
            含 ``adjusted`` / ``pit_class`` / ``live_isolated`` / ``live_dir`` / ``data_gap`` 等标记。
        """
        from alphaforge.providers.mcp_host import McpDataSource

        # 用一个无注入的轻量 source 复用三道变换实现（纯帧变换，不触网）。
        transformer = McpDataSource(mcp_call=None)
        # 变换①：PIT 标注与切片。
        out = transformer.annotate_pit(
            df, event_time_col=event_time_col, available_time_col=available_time_col, as_of=as_of
        )
        # 变换②：复权口径本地化（仅对价类帧有意义；对非价帧为无害标注）。
        out = transformer.mark_unadjusted(out)
        # 变换③：live-only 结构隔离。
        out = transformer.isolate_live(out, pit_class)

        meta: dict[str, Any] = {
            "pit_class": out.attrs.get("pit_class", pit_class),
            "pit_annotated": bool(out.attrs.get("pit_annotated", False)),
            "adjusted": bool(out.attrs.get("adjusted", False)),
            "readjust_note": out.attrs.get("readjust_note"),
            "live_isolated": bool(out.attrs.get("live_isolated", False)),
            "data_gap": bool(out.attrs.get("data_gap", False)),
            "data_gap_note": out.attrs.get("data_gap_note"),
            "as_of": as_of,
        }
        if pit_class == "live":
            # live 数据物理隔离到 runs/<id>/live/（replay 不可重算，不进回测面板）。
            rid = run_id or "unbound"
            live_dir = self.runs_dir / rid / "live"
            meta["live_dir"] = str(live_dir)
            meta["data_gap"] = True
            meta["data_gap_note"] = (
                f"pit_class=live：结构隔离至 {live_dir}，replay 不可重算，schema 校验拒绝其进回测面板。")
            log.info("live-only 隔离：%s（剔出回测面板）", live_dir)
        return out, meta
