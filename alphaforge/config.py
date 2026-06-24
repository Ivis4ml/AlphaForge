"""运行配置（迁移自 ``mfa/config.py``，新增 ``[market]`` 段，泛化 LimitConfig→TradabilityConfig）。

配置位于顶层（非 core），因为它跨层共享（market / providers / kernel 都读它）。core 不 import 它，
而是接收已构造好的纯参数（保持 core 可离线单测）。缓存键前缀加 ``market_id + caliber_version``。
"""

from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def _project_root() -> Path:
    """打包（PyInstaller）后包资源解包在 ``sys._MEIPASS``（含 configs/ 与 apps/gui，只读）；
    开发态为仓库根目录。"""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent.parent


def _data_home() -> Path:
    """可写工作区（runs/ 与 .cache/ 落在此）。打包后应用包只读，故运行产物写到用户目录。
    优先级：env ALPHAFORGE_HOME > 打包态 ~/AlphaForge > 开发态仓库根。"""
    env = os.environ.get("ALPHAFORGE_HOME")
    if env:
        return Path(env).expanduser()
    if getattr(sys, "frozen", False):
        return Path.home() / "AlphaForge"
    return _project_root()


PROJECT_ROOT = _project_root()
DATA_HOME = _data_home()
_DEFAULT_CONFIG = PROJECT_ROOT / "configs" / "default.toml"

# GUI 模型下拉的可选模型（{id, label}）。供 /api/config 透传给前端模型选择器，
# 与 GUI ApiConfig.models（Array<{id,label}>）契约一致。移植自 mfa.config.AVAILABLE_MODELS。
AVAILABLE_MODELS = [
    {"id": "claude-opus-4-8", "label": "Opus 4.8（最强）"},
    {"id": "claude-opus-4-6", "label": "Opus 4.6"},
    {"id": "claude-sonnet-4-6", "label": "Sonnet 4.6（快）"},
    {"id": "claude-haiku-4-5", "label": "Haiku 4.5（最快）"},
    {"id": "offline", "label": "Offline（离线确定性）"},
]
MODEL_IDS = [m["id"] for m in AVAILABLE_MODELS]


@dataclass
class DataConfig:
    root: str = "data"                 # 数据根（合成数据 / 缓存写在此）
    minute_dir: str = "minute"
    daily_dir: str = "daily"
    cache_dir: str = ".cache/panel"
    db_dir: str = "db"                 # 时序库根（分区 Parquet 分钟存储 + 可选 DuckDB 查询层）
    resolution: str = "1min"           # 美股以 1min 为目标分辨率
    synthetic: bool = True             # 无真实供应商时用合成 US 数据，保证可离线端到端运行
    synthetic_seed: int = 20260618
    prefer_db: bool = True             # DB 在区间内有真实数据时优先读 DB，否则回退合成
    ingest_provider: str = "mock"      # 默认采集供应商：mock | alpaca | polygon | alpha_vantage


@dataclass
class MarketConfig:
    market_id: str = "us_equity"       # us_equity | cn_ashare
    benchmark: str = "SPY"


@dataclass
class UniverseConfig:
    mode: str = "liquidity"            # liquidity | index_member
    min_listed_days: int = 60
    exclude_risk: bool = True          # 剔除破产风险 / 上市首日
    min_price: float = 5.0             # 低价股剔除阈值（美股 < $5）
    top_liquidity_n: int = 100
    liquidity_lookback_days: int = 20
    require_borrowable: bool = False   # 做空池：借券可得（首轮占位）


@dataclass
class TradabilityConfig:
    """泛化自 A 股 LimitConfig：美股 LULD band + 全市场熔断。"""
    luld_tier1_pct: float = 0.05       # tier-1 证券 LULD 带宽（示例，时段化由实现细化）
    luld_tier2_pct: float = 0.10
    luld_band_minutes: int = 5         # LULD reference 滚动窗（前 5min 均价）
    luld_pause_minutes: int = 5        # 触发后暂停时长
    circuit_l1: float = 0.07           # 全市场熔断 L1（基准日内跌 7%）
    circuit_l2: float = 0.13
    circuit_l3: float = 0.20
    # A 股回归用（cn_ashare 读取）
    cn_main_board: str = "0.10"
    cn_chinext_star: str = "0.20"
    cn_st: str = "0.05"
    sell_postpone: bool = False        # 美股 T+0 无顺延


@dataclass
class BacktestConfig:
    # 美股买点示例（migration.html §08）；frozen 为 1min 口径，active 为粗分辨率等价替代。
    frozen_buy_times: list[str] = field(default_factory=lambda: ["09:31", "09:35", "09:45", "10:00", "14:45", "15:55"])
    active_buy_times: list[str] = field(default_factory=lambda: ["09:35", "10:00", "10:30", "13:00", "14:45", "15:55"])
    top_quantiles: list[float] = field(default_factory=lambda: [0.10, 0.05, 0.01])
    holding: str = "intraday_close"    # T+0：intraday_close（end_of_day）| n_minutes_later

    def buy_times(self, resolution: str) -> list[str]:
        return self.frozen_buy_times if resolution == "1min" else self.active_buy_times


@dataclass
class AgentConfig:
    provider: str = "claude_cli"       # claude_cli | offline | anthropic | openai
    model: str = "claude-sonnet-4-6"
    react_model: str = "claude-haiku-4-5"
    llm_mode: str = "auto"             # explore | replay | auto
    search_mode: str = "grpo"          # grpo | grpo_mcts | both
    reward_mode: str = "multi"
    fdr_alpha: float = 0.10
    n_lenses: int = 6
    per_lens: int = 2
    combo_max_rounds: int = 20
    mcts_c_puct: float = 1.4
    mcts_max_combo: int = 5
    max_rounds: int = 3
    candidates_per_round: int = 4
    discovery_trials: int = 12


@dataclass
class CostConfig:
    commission_bps: float = 0.5        # 美股佣金（多数券商近零，留小额）
    stamp_bps: float = 0.0             # 美股无印花税
    slippage_bps: float = 3.0          # 单边滑点 / 冲击假设
    borrow_bps: float = 0.0            # 做空借券成本（首轮 0，P3 扩展）

    def to_model(self):
        from alphaforge.core.backtest.cost import CostModel
        return CostModel(self.commission_bps, self.stamp_bps, self.slippage_bps)


@dataclass
class RiskModelConfig:
    pca_k: int = 3
    pca_window: int = 250
    reestimate_freq: int = 20
    min_periods: int = 120


@dataclass
class CapacityConfig:
    impact_coef: float = 0.5
    adv_window: int = 20
    max_participation: float = 0.10
    aum_grid: list[float] = field(default_factory=lambda: [1e7, 5e7, 1e8, 5e8, 1e9])


@dataclass
class SentimentConfig:
    enabled: bool = True
    sources: list[str] = field(default_factory=lambda: ["reuters", "bloomberg", "wsj"])
    fear_greed: bool = True
    model_version: str = "lexicon-en-fin-v1"   # 情绪模型版本（内容寻址缓存固化）


@dataclass
class AppConfig:
    caliber_version: str = "v0.1-us-1min-standin"
    reference_doc: str = "docs/migration.html"
    seed: int = 20260618
    neutralize: bool = True
    neutralize_beta: bool = False

    data: DataConfig = field(default_factory=DataConfig)
    market: MarketConfig = field(default_factory=MarketConfig)
    universe: UniverseConfig = field(default_factory=UniverseConfig)
    tradability: TradabilityConfig = field(default_factory=TradabilityConfig)
    backtest: BacktestConfig = field(default_factory=BacktestConfig)
    agent: AgentConfig = field(default_factory=AgentConfig)
    cost: CostConfig = field(default_factory=CostConfig)
    risk_model: RiskModelConfig = field(default_factory=RiskModelConfig)
    capacity: CapacityConfig = field(default_factory=CapacityConfig)
    sentiment: SentimentConfig = field(default_factory=SentimentConfig)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def resolution(self) -> str:
        return self.data.resolution

    @property
    def representative_combo(self) -> tuple[str, str]:
        """代表性买卖组合（单因子快评 / 显著性默认口径）。"""
        bts = self.backtest.buy_times(self.resolution)
        return (bts[1] if len(bts) > 1 else bts[0], bts[-1])

    @property
    def cache_prefix(self) -> str:
        """缓存键前缀：market_id + caliber_version（迁移期清空旧缓存防键碰撞）。"""
        return f"{self.market.market_id}__{self.caliber_version}"


def _merge(dc, section: dict) -> None:
    for k, v in section.items():
        if hasattr(dc, k):
            setattr(dc, k, v)


def load_config(path: str | Path | None = None) -> AppConfig:
    cfg = AppConfig()
    p = Path(path) if path else _DEFAULT_CONFIG
    if not p.exists():
        return cfg
    raw = tomllib.loads(p.read_text(encoding="utf-8"))
    cfg.raw = raw
    for key in ("caliber_version", "reference_doc", "neutralize", "neutralize_beta"):
        if key in raw:
            setattr(cfg, key, raw[key])
    if "run" in raw and "seed" in raw["run"]:
        cfg.seed = raw["run"]["seed"]
    _merge(cfg.data, raw.get("data", {}))
    _merge(cfg.market, raw.get("market", {}))
    _merge(cfg.universe, raw.get("universe", {}))
    _merge(cfg.tradability, raw.get("tradability", {}))
    _merge(cfg.backtest, raw.get("backtest", {}))
    _merge(cfg.agent, raw.get("agent", {}))
    _merge(cfg.cost, raw.get("cost", {}))
    _merge(cfg.risk_model, raw.get("risk_model", {}))
    _merge(cfg.capacity, raw.get("capacity", {}))
    _merge(cfg.sentiment, raw.get("sentiment", {}))
    # 相对的缓存 / 数据路径解析到可写工作区 DATA_HOME（打包态应用包只读，须落用户目录）。
    if not Path(cfg.data.cache_dir).is_absolute():
        cfg.data.cache_dir = str(DATA_HOME / cfg.data.cache_dir)
    if not Path(cfg.data.root).is_absolute():
        cfg.data.root = str(DATA_HOME / cfg.data.root)
    if not Path(cfg.data.db_dir).is_absolute():
        cfg.data.db_dir = str(DATA_HOME / cfg.data.db_dir)
    return cfg
