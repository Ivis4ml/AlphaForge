"""命令行入口（apps 层，可 import 全部下层）：pipeline / agent-react / discover / fear-greed /
sentiment / build-panel / list-runs / serve / doctor。

用法：``alphaforge <command> [args]`` 或 ``python3 -m alphaforge.apps.cli <command>``。

结构移植自 A 股 ``mfa/cli.py``（argparse 子命令 + 各 cmd_* 惰性 import 下层 + ``main()`` 入口），
按 AlphaForge 新分层重接到 ``alphaforge.apps.pipeline`` / ``alphaforge.kernel`` / ``alphaforge.providers``。
所有命令离线可复现：``--llm`` 显式开启 LLM 强化，否则强制 offline 确定性 provider。
"""

from __future__ import annotations

import argparse
import json
import sys

from alphaforge.config import load_config
from alphaforge.core.utils import get_logger

log = get_logger("alphaforge.apps.cli")


# ===========================================================================
# 公共参数 / 工具
# ===========================================================================


def _add_range(p: argparse.ArgumentParser) -> None:
    p.add_argument("--start", default="2025-06-01")
    p.add_argument("--end", default="2025-08-31")
    p.add_argument("--config", default=None, help="配置 TOML 路径；缺省用内置默认口径")


def _symbols(arg: str | None) -> list[str] | None:
    if not arg:
        return None
    out = [s.strip() for s in arg.split(",") if s.strip()]
    return out or None


def _dump(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


# ===========================================================================
# 子命令
# ===========================================================================


def cmd_pipeline(args) -> int:
    """全链路 eval pipeline → 打印 run_id + summary。"""
    from alphaforge.apps.pipeline import run_pipeline
    from alphaforge.kernel.runtime.artifacts import read_artifact

    cfg = load_config(args.config)
    run_id = run_pipeline(
        cfg, args.start, args.end,
        symbols=_symbols(args.symbols),
        max_factors=args.max_factors,
        with_experiments=False,
        use_llm=bool(args.llm),
        with_sentiment=not args.no_sentiment,
    )
    idx = read_artifact(run_id, "index") or {}
    print(f"完成：runs/{run_id}")
    _dump({"run_id": run_id, "summary": idx.get("summary", {}),
           "artifacts": idx.get("artifacts", [])})
    return 0


def cmd_agent_react(args) -> int:
    """单票 ReAct 日内研究 Agent → 打印 run_id + 主判断。"""
    from alphaforge.kernel.runtime.artifacts import read_artifact
    from alphaforge.kernel.runtime.react_agent import run_react

    cfg = load_config(args.config)
    run_id = run_react(cfg, args.symbol, args.task, args.start, args.end,
                       use_llm=bool(args.llm), model=args.model)
    run = read_artifact(run_id, "react_run") or {}
    rep = run.get("report", {}) if isinstance(run, dict) else {}
    _dump({"run_id": run_id, "symbol": args.symbol, "provider": run.get("provider"),
           "used_llm": run.get("used_llm"), "n_steps": len(run.get("steps", [])),
           "best_factor": run.get("best_factor"), "verdict": rep.get("verdict")})
    return 0


def cmd_discover(args) -> int:
    """因子发现：通过全链路 pipeline 跑发现阶段（含 sealed-once 治理），打印发现摘要。

    pipeline 已内置密封发现阶段（``run_discovery`` + SealedOnceLedger + KernelGate）；
    ``--trials`` 临时覆盖 ``cfg.agent.discovery_trials`` 控制搜索预算。
    """
    from dataclasses import replace

    from alphaforge.apps.pipeline import run_pipeline
    from alphaforge.kernel.runtime.artifacts import read_artifact

    cfg = load_config(args.config)
    if args.trials is not None:
        cfg = replace(cfg, agent=replace(cfg.agent, discovery_trials=int(args.trials)))
    run_id = run_pipeline(cfg, args.start, args.end, symbols=_symbols(args.symbols),
                          use_llm=bool(args.llm), with_sentiment=False)
    disc = read_artifact(run_id, "discovery") or {}
    _dump({"run_id": run_id, "discovery_summary": disc.get("summary", {}),
           "windows": disc.get("windows"), "error": disc.get("error")})
    return 0


def cmd_fear_greed(args) -> int:
    """打印 Fear&Greed 指数（基于新建面板）+ 各分量。"""
    from alphaforge.providers.data.panel import build_panel
    from alphaforge.providers.sentiment.fear_greed import fear_greed_index

    cfg = load_config(args.config)
    panel, _meta = build_panel(cfg, args.start, args.end, use_cache=True)
    if panel is None or panel.empty:
        _dump({"available": False, "range": [args.start, args.end], "error": "区间内无面板数据"})
        return 1
    fg = fear_greed_index(panel, benchmark_symbol=cfg.market.benchmark)
    _dump(fg)
    return 0


def cmd_sentiment(args) -> int:
    """打印新闻 digest 摘要（多源新闻聚合 + Fear&Greed）。"""
    from alphaforge.providers.data.panel import build_panel
    from alphaforge.providers.sentiment.digest import build_news_digest
    from alphaforge.providers.sentiment.fear_greed import fear_greed_index
    from alphaforge.providers.sentiment.news import MultiSourceNews

    cfg = load_config(args.config)
    tickers = _symbols(args.tickers)
    if tickers is None:
        panel, _meta = build_panel(cfg, args.start, args.end, use_cache=True)
        tickers = sorted(panel["symbol"].unique().tolist()) if panel is not None and len(panel) else []
        fg = fear_greed_index(panel, benchmark_symbol=cfg.market.benchmark) \
            if panel is not None and len(panel) else None
    else:
        fg = None
    sources = list(getattr(cfg.sentiment, "sources", ["reuters", "bloomberg", "wsj"]))
    items = MultiSourceNews(sources=sources, seed=cfg.seed).fetch(tickers, args.start, args.end)
    digest = build_news_digest(items, args.start, args.end, fear_greed=fg, provider="offline")
    _dump({"range": [args.start, args.end], "n_tickers": len(tickers),
           "n_news": digest.get("n_news"), "themes": digest.get("themes"),
           "summary": digest.get("summary"), "fear_greed": digest.get("fear_greed")})
    return 0


def cmd_build_panel(args) -> int:
    """构建 PIT 面板 → 打印形状 + 质量报告。"""
    from alphaforge.providers.data.panel import build_panel
    from alphaforge.providers.data.quality import quality_report

    cfg = load_config(args.config)
    panel, meta = build_panel(cfg, args.start, args.end, symbols=_symbols(args.symbols),
                              use_cache=not args.no_cache)
    q = quality_report(panel, meta)
    _dump({"shape": [int(len(panel)), int(panel.shape[1]) if panel is not None else 0],
           "n_symbols": meta.get("n_symbols"), "n_days": meta.get("minute_days_available"),
           "quality_ok": q.get("ok"), "quality": {k: v for k, v in q.items() if k != "detail"}})
    return 0


def cmd_list_runs(args) -> int:
    """列出 RUNS_DIR 下所有运行。"""
    from alphaforge.kernel.runtime.artifacts import list_runs

    _dump(list_runs())
    return 0


def cmd_serve(args) -> int:
    """启动 HTTP API 服务（绑定 127.0.0.1:<port>）。"""
    from alphaforge.apps.server import serve

    serve(port=args.port)
    return 0


def cmd_doctor(args) -> int:
    """环境自检：Python 版本 / 依赖 / claude CLI 可用性 / 合成数据健全性。"""
    import importlib
    import platform
    import shutil

    print("== AlphaForge 环境与数据自检 ==")
    ok = True

    # 1) Python 版本（pyproject 要求 >=3.11）
    pyver = sys.version_info
    py_ok = (pyver.major, pyver.minor) >= (3, 11)
    ok = ok and py_ok
    print(f"  [{'OK' if py_ok else '不满足'}] Python {platform.python_version()}（要求 >= 3.11）")

    # 2) 依赖
    for mod in ("numpy", "pandas", "scipy", "pyarrow", "requests"):
        try:
            m = importlib.import_module(mod)
            print(f"  [OK] {mod} {getattr(m, '__version__', '?')}")
        except ImportError:
            ok = False
            print(f"  [缺失] {mod}（pip install {mod}）")

    # 3) claude CLI 可用性（LLM provider claude_cli 依赖）
    claude_path = shutil.which("claude")
    print(f"  [{'OK' if claude_path else '缺失'}] claude CLI: {claude_path or '未安装（仅影响 --llm；离线模式不需要）'}")
    try:
        from alphaforge.kernel import llm
        cfg = load_config(args.config)
        print(f"  [信息] LLM provider={cfg.agent.provider} available={llm.available(cfg.agent.provider)} "
              f"mode={llm.get_llm_mode()}")
    except Exception as e:  # noqa: BLE001
        print(f"  [警告] LLM 探测失败：{e}")

    # 4) 合成数据健全性：建一个 1 天小面板
    try:
        from alphaforge.providers.data.panel import build_panel
        cfg = load_config(args.config)
        panel, meta = build_panel(cfg, "2025-06-02", "2025-06-02", use_cache=False)
        n_rows = int(len(panel)) if panel is not None else 0
        sane = n_rows > 0
        ok = ok and sane
        print(f"  [{'OK' if sane else '异常'}] 合成数据：1 日面板 {n_rows} 行 / "
              f"{meta.get('n_symbols')} 股 / {meta.get('minute_days_available')} 交易日")
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f"  [异常] 合成数据健全性检查失败：{e}")

    cfg = load_config(args.config)
    print(f"  口径版本: {cfg.caliber_version} | 市场: {cfg.market.market_id} | "
          f"分辨率: {cfg.resolution} | 参考文档: {getattr(cfg, 'reference_doc', '')}")
    print("== 自检", "通过 ==" if ok else "存在问题 ==")
    return 0 if ok else 1


def cmd_ingest(args) -> int:
    """回填真实分钟数据到 DB（断点续传，幂等）。

    在你本机用你的 API key 运行：
      ALPACA_API_KEY_ID=.. ALPACA_API_SECRET_KEY=.. alphaforge ingest --provider alpaca --universe major --start-month 2018-01 --end-month 2025-06
      POLYGON_API_KEY=.. alphaforge ingest --provider polygon --universe russell1000 --start-month 2015-01 --end-month 2025-06
    此沙箱无外网/无 key，用 --provider mock 可验证全链路（合成数据落库）。
    """
    from alphaforge.providers.db.minute_db import MinuteDB
    from alphaforge.providers.ingest.clients import make_provider
    from alphaforge.providers.ingest.ingester import Ingester
    from alphaforge.providers.ingest.universe import load_universe

    try:
        from alphaforge.providers.crawlers.infra.rate_limiter import RateLimiter
    except Exception:  # pragma: no cover
        RateLimiter = None  # type: ignore

    cfg = load_config(args.config)
    provider_name = args.provider or cfg.data.ingest_provider
    pkw = {"seed": 1} if provider_name == "mock" else {}
    provider = make_provider(provider_name, **pkw)
    if not provider.available():
        print(f"[警告] provider={provider_name} 不可用（缺 API key 或外网）。"
              "\n  Alpaca:  设 ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY（免费档 IEX，2016+）"
              "\n  Polygon: 设 POLYGON_API_KEY（REST）或 POLYGON_S3_* （flat-file 批量回填，推荐）"
              "\n  或用 --provider mock 验证全链路。")
        if provider_name != "mock":
            return 2
    syms = _symbols(args.symbols) or load_universe(args.universe)
    qps = float(args.qps)
    rl = RateLimiter(qps=qps) if (RateLimiter and qps > 0) else None
    db = MinuteDB(cfg.data.db_dir)
    ing = Ingester(db, provider, rate_limiter=rl)

    def on_progress(done, total, sym, month, status):
        if done == 1 or done % 25 == 0 or done == total:
            print(f"  [{done}/{total}] {sym} {month} -> {status}")

    print(f"开始采集 provider={provider_name} 标的={len(syms)} 月={args.start_month}..{args.end_month} "
          f"qps={qps} db={cfg.data.db_dir}")
    summary = ing.backfill(syms, args.start_month, args.end_month, resume=not args.no_resume,
                           extended_hours=args.extended_hours, on_progress=on_progress,
                           ingested_utc=args.ingested_utc)
    _dump({"provider": provider_name, "n_symbols": len(syms), **summary, "db": db.stats()})
    return 0


def cmd_db(args) -> int:
    """DB 状态 / 统计 / 标的列表。"""
    from alphaforge.providers.db.minute_db import MinuteDB

    cfg = load_config(args.config)
    db = MinuteDB(cfg.data.db_dir)
    if args.action == "symbols":
        _dump(db.symbols())
    else:
        _dump({"db_dir": cfg.data.db_dir, **db.stats()})
    return 0


# ===========================================================================
# 入口
# ===========================================================================


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="alphaforge",
                                     description="AlphaForge · agentic 因子研究平台命令行")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("pipeline", help="全链路 eval pipeline")
    _add_range(p)
    p.add_argument("--symbols", default=None, help="逗号分隔标的；缺省自动选池")
    p.add_argument("--max-factors", type=int, default=None)
    p.add_argument("--no-sentiment", action="store_true", help="跳过舆情阶段")
    p.add_argument("--llm", action="store_true", help="启用 LLM 强化发现/搜寻（默认离线确定性）")
    p.set_defaults(func=cmd_pipeline)

    p = sub.add_parser("agent-react", help="单票 ReAct 日内研究 Agent")
    p.add_argument("--symbol", default="AAPL")
    p.add_argument("--task", default="研究该股分钟线，判断短周期动量/反转机会，输出可回测、可解释、可风控的日内策略草案")
    p.add_argument("--start", default="2025-06-01")
    p.add_argument("--end", default="2025-07-31")
    p.add_argument("--config", default=None)
    p.add_argument("--llm", action="store_true", help="启用 LLM 调度（默认离线确定性顺序）")
    p.add_argument("--model", default=None, help="ReAct 调度模型 id（默认取 cfg.agent.react_model）")
    p.set_defaults(func=cmd_agent_react)

    p = sub.add_parser("discover", help="因子发现（经 pipeline 密封发现阶段）")
    _add_range(p)
    p.add_argument("--symbols", default=None)
    p.add_argument("--trials", type=int, default=None, help="发现试验数（覆盖 cfg.agent.discovery_trials）")
    p.add_argument("--llm", action="store_true")
    p.set_defaults(func=cmd_discover)

    p = sub.add_parser("fear-greed", help="Fear&Greed 指数 + 分量")
    _add_range(p)
    p.set_defaults(func=cmd_fear_greed)

    p = sub.add_parser("sentiment", help="新闻 digest 摘要")
    _add_range(p)
    p.add_argument("--tickers", default=None, help="逗号分隔标的；缺省由面板选池")
    p.set_defaults(func=cmd_sentiment)

    p = sub.add_parser("build-panel", help="构建 PIT 面板 + 质量报告")
    _add_range(p)
    p.add_argument("--symbols", default=None)
    p.add_argument("--no-cache", action="store_true")
    p.set_defaults(func=cmd_build_panel)

    sub.add_parser("list-runs", help="列出所有运行").set_defaults(func=cmd_list_runs, config=None)

    p = sub.add_parser("serve", help="启动 HTTP API 服务")
    p.add_argument("--port", type=int, default=8787)
    p.set_defaults(func=cmd_serve, config=None)

    sub.add_parser("doctor", help="环境与数据自检").set_defaults(func=cmd_doctor, config=None)

    p = sub.add_parser("ingest", help="回填真实分钟数据到 DB（断点续传）")
    p.add_argument("--provider", default=None,
                   help="mock | alpaca | polygon | alpha_vantage（缺省取 cfg.data.ingest_provider）")
    p.add_argument("--universe", default="major",
                   help="股票池：major|sp500|nasdaq100|russell1000|etfs|megacaps")
    p.add_argument("--symbols", default=None, help="逗号分隔标的（覆盖 --universe）")
    p.add_argument("--start-month", default="2018-01", help="起始月 YYYY-MM")
    p.add_argument("--end-month", default="2025-06", help="结束月 YYYY-MM")
    p.add_argument("--qps", default="2.0", help="限速（每秒请求数）")
    p.add_argument("--extended-hours", action="store_true", help="含盘前盘后")
    p.add_argument("--no-resume", action="store_true", help="不跳过已完成 (symbol,month)")
    p.add_argument("--ingested-utc", default=None, help="固定入库时间戳（测试可复现用）")
    p.add_argument("--config", default=None)
    p.set_defaults(func=cmd_ingest)

    p = sub.add_parser("db", help="DB 状态 / 统计 / 标的列表")
    p.add_argument("action", choices=["stats", "symbols"], help="stats | symbols")
    p.add_argument("--config", default=None)
    p.set_defaults(func=cmd_db)

    args = parser.parse_args(argv)
    if not hasattr(args, "config"):
        args.config = None
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
