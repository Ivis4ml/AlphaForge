"""stdlib HTTP API + 静态 GUI 托管（apps 层；纯 stdlib http.server；离线安全）。

本文件是 A 股 ``mfa/api/server.py`` 的忠实移植：继承的 React GUI（``apps/gui/src/api.ts``）
按一份固定的 API 契约调用本服务，故路由结构、响应字段、任务状态机均与原 mfa 服务一致，
仅把 import 重接到 AlphaForge 新分层（apps / kernel / providers）并按美股口径替换数据源。

路由（与 GUI api.ts 一一对应）：
  GET  /api/health                          服务存活 + 版本
  GET  /api/runs                            运行列表（磁盘 index.json + 在途 job 合并）
  GET  /api/runs/<id>/<artifact>            读产物（artifact 可含一层子目录，如 experiments/exp1、react_run）
  GET  /api/runs/<id>/events?since=N        事件流增量轮询
  GET  /api/config                          当前口径配置快照
  GET  /api/toolkit                         工具登记 + 口径 + LLM 缓存统计
  GET  /api/jobs                            在途/历史任务状态
  GET  /api/minute?symbol=&date=            单股单日分钟 bar
  GET  /api/news?start=&end=                新闻 digest
  POST /api/run                             触发全链路 pipeline（后台线程）
  POST /api/agent-react                     触发单票 ReAct 研究（后台线程）
  POST /api/swarm                           触发群体搜索（后台线程）
  POST /api/agent-react/continue            ReAct 续跑（中途追问/干预）
  POST /api/jobs/cancel                     协作式取消某运行
  POST /api/explain                         术语/结果解释（LLM 退化为 glossary/fallback）
  POST /api/advisor-deepen                  把 advisor 评审深化为叙事
  DELETE /api/jobs/<id>                     移除内存任务记录（不删磁盘产物）
  其余路径                                   回退到 GUI dist 静态资源（SPA index.html 回退）。

设计要点（忠实于 mfa）：
- 仅 stdlib（``http.server``），无 flask / fastapi；保留 CORS 头与 OPTIONS 预检。
- 请求处理永不崩溃：每个 do_* 入口包在 try/except，异常转 JSON 错误，绝不让服务整体退出。
- 异步任务：模块级 ``_JOBS`` + 线程包装（_run_job / _run_react_job / _run_react_continue_job /
  _run_swarm_job），状态机 queued→running→done/error/cancelled；起线程前 ``register_cancel``
  杜绝"提交即取消"竞态，结束在 finally 中 ``clear_cancel``。
- apps 层可 import 全部下层（铁律允许）；下层模块/LLM 缺失时各分支退化为 JSON 错误或离线结果。
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from alphaforge.config import PROJECT_ROOT, load_config
from alphaforge.core.utils import clean_floats, get_logger
from alphaforge.kernel.io import events
from alphaforge.kernel.io.events import read_events
from alphaforge.kernel.runtime.artifacts import RUNS_DIR, list_runs, read_artifact

log = get_logger("alphaforge.apps.server")

# GUI 静态目录默认在工程内构建产物 apps/gui/dist；打包后可由 ALPHAFORGE_GUI_DIST 指向壳内置 dist。
GUI_DIST = (
    Path(os.environ["ALPHAFORGE_GUI_DIST"]).resolve()
    if os.environ.get("ALPHAFORGE_GUI_DIST")
    else PROJECT_ROOT / "alphaforge" / "apps" / "gui" / "dist"
)

# 异步任务表（job_id -> 状态 dict）：状态机 queued→running→done/error/cancelled。
_JOBS: dict[str, dict] = {}
_JOBS_LOCK = threading.Lock()


# ===========================================================================
# 后台任务线程包装（EventSink / set_current_run / clear_cancel 由下层入口处理）
# ===========================================================================


def _run_job(job_id: str, params: dict) -> None:
    """后台跑全链路 pipeline。EventSink 由 run_pipeline 内部建立（run_id == job_id）。"""
    from dataclasses import replace

    from alphaforge.apps.pipeline import run_pipeline

    with _JOBS_LOCK:
        _JOBS[job_id].update(status="running", started=_dt.datetime.now().isoformat(timespec="seconds"))
    try:
        cfg = load_config()
        # GUI 表单覆盖：组合搜索策略 / reward 口径 / FDR 阈值 / LLM 模型（默认 LLM 始终开启）。
        ov: dict = {}
        if params.get("search_mode") in ("grpo", "grpo_mcts", "both"):
            ov["search_mode"] = params["search_mode"]
        if params.get("reward_mode"):
            ov["reward_mode"] = params["reward_mode"]
        if params.get("fdr_alpha") is not None:
            try:
                ov["fdr_alpha"] = min(0.5, max(0.001, float(params["fdr_alpha"])))   # 限幅在合理 FDR 区间
            except (TypeError, ValueError):
                pass
        if params.get("model"):
            ov["model"] = params["model"]

        # GRPO 视角数/每视角提案数/迭代轮数 与 MCTS 探索系数/最大组合因子数：均限幅后覆盖（GUI 自定义搜索预算）。
        def _ov_int(key: str, lo: int, hi: int) -> None:
            v = params.get(key)
            if v is None:
                return
            try:
                ov[key] = max(lo, min(hi, int(v)))
            except (TypeError, ValueError):
                pass

        def _ov_float(key: str, lo: float, hi: float) -> None:
            v = params.get(key)
            if v is None:
                return
            try:
                ov[key] = max(lo, min(hi, float(v)))
            except (TypeError, ValueError):
                pass

        _ov_int("n_lenses", 2, 32)           # 前 6 个为不同经济视角，>6 为多样化副本（拓宽群体采样）
        _ov_int("per_lens", 1, 5)
        _ov_int("combo_max_rounds", 5, 80)
        _ov_int("mcts_max_combo", 2, 8)
        _ov_float("mcts_c_puct", 0.1, 4.0)
        if ov:
            cfg = replace(cfg, agent=replace(cfg.agent, **ov))

        # 运行前数据新鲜度：是否实时增量爬取舆情（GUI refresh_crawl，默认开）→ 映射为 with_sentiment。
        with_sentiment = bool(params.get("refresh_crawl", True))

        max_factors = params.get("max_factors")
        run_id = run_pipeline(
            cfg,
            params.get("start", "2025-06-01"),
            params.get("end", "2025-08-31"),
            symbols=params.get("symbols"),
            run_id=job_id,
            max_factors=int(max_factors) if max_factors is not None else None,
            with_experiments=bool(params.get("with_experiments", True)),
            use_llm=bool(params.get("use_llm", True)),
            with_sentiment=with_sentiment,
        )
        with _JOBS_LOCK:
            _JOBS[job_id].update(status="done", run_id=run_id, finished=_dt.datetime.now().isoformat(timespec="seconds"))
    except events.RunCancelled:
        with _JOBS_LOCK:
            _JOBS[job_id].update(status="cancelled", finished=_dt.datetime.now().isoformat(timespec="seconds"))
    except Exception as e:  # noqa: BLE001
        log.exception("job 失败")
        with _JOBS_LOCK:
            _JOBS[job_id].update(status="error", error=str(e),
                                 finished=_dt.datetime.now().isoformat(timespec="seconds"))
    finally:
        events.clear_cancel(job_id)


def _run_react_job(job_id: str, params: dict) -> None:
    """后台跑单票 ReAct 研究。EventSink 由 run_react 内部建立（run_id == job_id）。"""
    from alphaforge.kernel.runtime.react_agent import run_react

    events.set_current_run(job_id)
    with _JOBS_LOCK:
        _JOBS[job_id].update(status="running", started=_dt.datetime.now().isoformat(timespec="seconds"))
    try:
        cfg = load_config()
        run_id = run_react(
            cfg,
            params.get("symbol", "AAPL"),
            params.get("task", "研究该股分钟线，判断短周期动量/反转机会，输出可回测、可解释、可风控的日内策略草案"),
            params.get("start", "2025-06-01"),
            params.get("end", "2025-07-31"),
            run_id=job_id,
            use_llm=bool(params.get("use_llm", True)),
            model=params.get("model"),
        )
        with _JOBS_LOCK:
            _JOBS[job_id].update(status="done", run_id=run_id, finished=_dt.datetime.now().isoformat(timespec="seconds"))
    except events.RunCancelled:
        with _JOBS_LOCK:
            _JOBS[job_id].update(status="cancelled", finished=_dt.datetime.now().isoformat(timespec="seconds"))
    except Exception as e:  # noqa: BLE001
        log.exception("react job 失败")
        with _JOBS_LOCK:
            _JOBS[job_id].update(status="error", error=str(e),
                                 finished=_dt.datetime.now().isoformat(timespec="seconds"))
    finally:
        events.clear_cancel(job_id)
        events.set_current_run(None)


def _run_react_continue_job(run_id: str, params: dict) -> None:
    """后台续跑已有 ReAct 运行（中途追问/干预），EventSink 在 continue_react 内续写。"""
    from alphaforge.kernel.runtime.react_agent import continue_react

    events.set_current_run(run_id)
    with _JOBS_LOCK:
        _JOBS[run_id].update(status="running", started=_dt.datetime.now().isoformat(timespec="seconds"))
    try:
        cfg = load_config()
        continue_react(cfg, run_id, params.get("instruction", ""),
                       use_llm=bool(params.get("use_llm", True)), model=params.get("model"))
        with _JOBS_LOCK:
            _JOBS[run_id].update(status="done", run_id=run_id, finished=_dt.datetime.now().isoformat(timespec="seconds"))
    except events.RunCancelled:
        with _JOBS_LOCK:
            _JOBS[run_id].update(status="cancelled", finished=_dt.datetime.now().isoformat(timespec="seconds"))
    except Exception as e:  # noqa: BLE001
        log.exception("react continue job 失败")
        with _JOBS_LOCK:
            _JOBS[run_id].update(status="error", error=str(e),
                                 finished=_dt.datetime.now().isoformat(timespec="seconds"))
    finally:
        events.clear_cancel(run_id)
        events.set_current_run(None)


def _run_swarm_job(run_id: str, params: dict) -> None:
    """后台跑群体搜索。EventSink 由 run_swarm 内部建立（run_id == job_id）。"""
    from alphaforge.kernel.subagents.swarm import run_swarm

    events.set_current_run(run_id)
    with _JOBS_LOCK:
        _JOBS[run_id].update(status="running", started=_dt.datetime.now().isoformat(timespec="seconds"))
    try:
        cfg = load_config()
        run_swarm(cfg, mode=params.get("mode", "factors"), goal=params.get("goal", ""),
                  start=params.get("start", "2025-06-01"), end=params.get("end", "2025-07-31"),
                  symbols=params.get("symbols"), n_workers=int(params.get("n_workers", 4)),
                  use_llm=bool(params.get("use_llm", True)), model=params.get("model"), run_id=run_id)
        with _JOBS_LOCK:
            _JOBS[run_id].update(status="done", run_id=run_id, finished=_dt.datetime.now().isoformat(timespec="seconds"))
    except events.RunCancelled:
        with _JOBS_LOCK:
            _JOBS[run_id].update(status="cancelled", finished=_dt.datetime.now().isoformat(timespec="seconds"))
    except Exception as e:  # noqa: BLE001
        log.exception("swarm job 失败")
        with _JOBS_LOCK:
            _JOBS[run_id].update(status="error", error=str(e),
                                 finished=_dt.datetime.now().isoformat(timespec="seconds"))
    finally:
        events.clear_cancel(run_id)
        events.set_current_run(None)


# ===========================================================================
# 请求处理器
# ===========================================================================


class Handler(BaseHTTPRequestHandler):
    server_version = "AlphaForge-HTTP/0.1"

    def log_message(self, *a) -> None:  # 静音默认访问日志
        pass

    # ---- 低层响应 ----

    def _send(self, obj, code: int = 200, ctype: str = "application/json") -> None:
        body = obj if isinstance(obj, (bytes, bytearray)) else \
            json.dumps(clean_floats(obj), ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _read_json_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
        except (TypeError, ValueError):
            length = 0
        if length <= 0:
            return {}
        raw = self.rfile.read(length) or b"{}"
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    # ---- HTTP 动词（统一 try/except 包裹，使任何分支异常都转 JSON 错误，绝不崩服务）----

    def do_OPTIONS(self) -> None:
        try:
            self._send(b"", code=204, ctype="text/plain")
        except Exception as e:  # noqa: BLE001
            log.debug("OPTIONS 处理异常（忽略）：%s", e)

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        try:
            self._route_get()
        except Exception as e:  # noqa: BLE001
            log.exception("GET 处理异常")
            self._safe_error(e)

    def do_POST(self) -> None:
        try:
            self._route_post()
        except Exception as e:  # noqa: BLE001
            log.exception("POST 处理异常")
            self._safe_error(e)

    def do_DELETE(self) -> None:
        try:
            self._route_delete()
        except Exception as e:  # noqa: BLE001
            log.exception("DELETE 处理异常")
            self._safe_error(e)

    def _safe_error(self, e: Exception) -> None:
        try:
            self._send({"error": str(e)}, code=500)
        except Exception:  # noqa: BLE001
            pass   # 连接已断或写入失败：吞掉，绝不让异常冒出处理器

    # ---- GET 路由 ----

    def _route_get(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parsed.query

        if path == "/api/health":
            return self._send({"ok": True, "service": "alphaforge"})
        if path == "/api/runs":
            return self._send(self._runs_with_jobs())
        if path == "/api/config":
            return self._send(self._config())
        if path == "/api/toolkit":
            return self._send(self._toolkit())
        if path == "/api/skills":
            return self._send(self._skills())
        if path == "/api/jobs":
            with _JOBS_LOCK:
                return self._send(list(_JOBS.values()))
        if path.startswith("/api/minute"):
            return self._minute(query)
        if path.startswith("/api/news"):
            return self._news(query)
        if path.startswith("/api/runs/"):
            parts = path[len("/api/runs/"):].split("/", 1)
            if len(parts) == 2:
                run_id, sub = parts
                if sub == "events":
                    return self._events(run_id, query)
                art = read_artifact(run_id, sub)
                return self._send(art if art is not None else {"error": "not found"},
                                  code=200 if art is not None else 404)
            return self._send({"error": "缺少产物名"}, code=404)
        if path.startswith("/api/"):
            return self._send({"error": f"unknown endpoint: {path}"}, code=404)
        return self._serve_static(path)

    # ---- GET 各端点实现 ----

    def _config(self) -> dict:
        from alphaforge.config import AVAILABLE_MODELS

        cfg = load_config()
        # limit_ratios：A 股为涨跌停比率字典；美股映射为 LULD band + 熔断阈值（GUI 仅作展示，结构兼容）。
        limit_ratios = {
            "luld_tier1": cfg.tradability.luld_tier1_pct,
            "luld_tier2": cfg.tradability.luld_tier2_pct,
            "circuit_l1": cfg.tradability.circuit_l1,
            "circuit_l2": cfg.tradability.circuit_l2,
            "circuit_l3": cfg.tradability.circuit_l3,
        }
        return {
            "caliber_version": cfg.caliber_version,
            "resolution": cfg.resolution,
            "buy_times": cfg.backtest.buy_times(cfg.resolution),
            "top_quantiles": cfg.backtest.top_quantiles,
            "limit_ratios": limit_ratios,
            "universe_mode": cfg.universe.mode,
            "benchmark": cfg.market.benchmark,
            "models": AVAILABLE_MODELS,
            "react_default_model": cfg.agent.react_model,
        }

    def _toolkit(self) -> dict:
        from alphaforge.kernel import llm
        from alphaforge.kernel.runtime.toolkit import TOOL_REGISTRY, caliber

        cfg = load_config()
        try:
            cache = llm.cache_stats()
        except Exception as e:  # noqa: BLE001
            cache = {"error": str(e)}
        return {"tools": list(TOOL_REGISTRY), "caliber": caliber(cfg), "llm_cache": cache}

    def _skills(self) -> list[dict]:
        """一方 Skill 登记（只读）：name / kind / owner / touches_sealed / counts_dsr / description。"""
        try:
            from alphaforge.kernel.skills import SkillRegistry, load_first_party

            reg = SkillRegistry()
            load_first_party(reg)
            out = []
            for name in reg.list():
                d = reg.get(name)
                g = getattr(d, "guardrails", {}) or {}
                out.append({
                    "name": name,
                    "kind": getattr(d, "kind", ""),
                    "owner": getattr(d, "owner", "first-party"),
                    "touches_sealed": g.get("touches_sealed"),
                    "counts_dsr": bool((g.get("trial_budget") or {}).get("planned")),
                    "description": getattr(d, "description", ""),
                })
            return out
        except Exception as e:  # noqa: BLE001
            log.warning("skills 列举失败：%s", e)
            return []

    def _runs_with_jobs(self) -> list[dict]:
        """合并已完成运行（磁盘 index.json）与在途任务（_JOBS：running/queued/error/cancelled）。

        运行中的 run 尚无 index.json，只列磁盘会漏掉它（"切换任务后切不回正在运行的项目"）；
        此处把在途任务合并进来并标 status/running，使其可在 GUI 运行选择器中被选回并显示实时状态。
        """
        runs = list_runs()
        by_id: dict[str, dict] = {}
        for r in runs:
            r.setdefault("status", "done")
            by_id[r.get("run_id")] = r
        with _JOBS_LOCK:
            jobs = list(_JOBS.values())
        for job in jobs:
            jid = job.get("run_id") or job.get("job_id")
            if not jid:
                continue
            status = job.get("status", "queued")
            existing = by_id.get(jid)
            if existing is not None:
                # 已写盘但任务仍登记（如续跑）：以任务状态为准。
                existing["status"] = status
                if status in ("running", "queued"):
                    existing["running"] = True
                continue
            if status not in ("running", "queued", "error", "cancelled"):
                continue
            params = job.get("params") or {}
            rng = [params.get("start"), params.get("end")] if params.get("start") else None
            kind = job.get("kind")
            label = {"react": "研究", "swarm": "群体", "react-continue": "续跑"}.get(kind, "全链路")
            title = f"运行中 · {label}" + (f" · {rng[0]}→{rng[1]}" if rng else "")
            runs.insert(0, {
                "run_id": jid, "title": title, "status": status,
                "running": status in ("running", "queued"),
                "kind": kind, "range": rng,
                "has_events": (RUNS_DIR / jid / "events.jsonl").exists(),
                "created": job.get("started") or job.get("finished"),
            })
        return runs

    def _events(self, run_id: str, query: str) -> None:
        try:
            since = int(parse_qs(query).get("since", ["0"])[0] or 0)
        except (ValueError, TypeError):
            since = 0
        evs = read_events(RUNS_DIR / run_id / "events.jsonl", since=since)
        has_index = (RUNS_DIR / run_id / "index.json").exists()
        with _JOBS_LOCK:
            job = _JOBS.get(run_id)
        status = job.get("status") if job else ("done" if has_index else "unknown")
        # 在途任务（含续跑）优先：即便 index.json 已存在也视为未完成。
        if status in ("running", "queued"):
            done = False
        elif status in ("done", "error", "cancelled"):
            done = True   # cancelled 是终止态：否则前端直播轮询永不停止、回放控件不出现
        else:
            done = has_index
        last_seq = evs[-1]["seq"] if evs else since
        return self._send({"events": evs, "done": done, "status": status, "last_seq": last_seq})

    def _minute(self, query: str) -> None:
        q = parse_qs(query)
        symbol = (q.get("symbol", [""])[0] or "").strip()
        date = (q.get("date", [""])[0] or "").strip()
        if not symbol or not date:
            return self._send({"error": "需要 symbol 与 date 参数"}, code=400)
        try:
            from alphaforge.providers.data.panel import build_panel

            cfg = load_config()
            panel, _meta = build_panel(cfg, date, date, symbols=[symbol], use_cache=True)
            if panel is None or panel.empty:
                return self._send({"symbol": symbol, "date": date, "bars": [],
                                   "error": "无该股该日分钟数据"}, code=404)
            sub = panel[panel["symbol"].astype(str) == str(symbol)].sort_values("minute")
            if sub.empty:
                return self._send({"symbol": symbol, "date": date, "bars": [],
                                   "error": "无该股该日分钟数据"}, code=404)
            cols = [c for c in ["minute", "open", "high", "low", "close", "volume", "amount"] if c in sub.columns]
            bars = sub[cols].to_dict("records")
            return self._send({"symbol": symbol, "date": date, "bars": clean_floats(bars)})
        except Exception as e:  # noqa: BLE001
            return self._send({"error": str(e)}, code=500)

    def _news(self, query: str) -> None:
        q = parse_qs(query)
        date = (q.get("date", [""])[0] or "").strip()
        start = (q.get("start", [date])[0] or date).strip()
        end = (q.get("end", [date])[0] or date).strip()
        if not start:
            return self._send({"error": "需要 date 或 start/end 参数"}, code=400)
        if not end:
            end = start
        try:
            from alphaforge.providers.sentiment.digest import build_news_digest
            from alphaforge.providers.sentiment.news import MultiSourceNews

            cfg = load_config()
            sources = list(getattr(cfg.sentiment, "sources", ["reuters", "bloomberg", "wsj"]))
            news = MultiSourceNews(sources=sources, seed=cfg.seed)
            # 无显式标的：用基准作占位 ticker，保证 digest 有可聚合输入（确定性、离线）。
            tickers = [cfg.market.benchmark]
            items = news.fetch(tickers, start, end)
            digest = build_news_digest(items, start, end, provider="offline")
            return self._send(clean_floats(digest))
        except Exception as e:  # noqa: BLE001
            return self._send({"error": str(e)}, code=500)

    # ---- POST 路由 ----

    def _route_post(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/run":
            return self._post_run()
        if path == "/api/agent-react":
            return self._post_react()
        if path == "/api/swarm":
            return self._post_swarm()
        if path == "/api/agent-react/continue":
            return self._post_react_continue()
        if path == "/api/jobs/cancel":
            return self._post_cancel()
        if path == "/api/explain":
            return self._post_explain()
        if path == "/api/advisor-deepen":
            return self._post_advisor_deepen()
        return self._send({"error": f"unknown endpoint: {path}"}, code=404)

    def _post_run(self) -> None:
        params = self._read_json_body()
        job_id = f"run_{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
        with _JOBS_LOCK:
            _JOBS[job_id] = {"job_id": job_id, "run_id": job_id, "status": "queued",
                             "kind": "pipeline", "params": params}
        events.register_cancel(job_id)   # 起线程前注册，杜绝"提交即取消"竞态
        threading.Thread(target=_run_job, args=(job_id, params), daemon=True).start()
        return self._send({"job_id": job_id, "status": "queued"})

    def _post_react(self) -> None:
        params = self._read_json_body()
        job_id = f"react_{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
        with _JOBS_LOCK:
            _JOBS[job_id] = {"job_id": job_id, "run_id": job_id, "status": "queued",
                             "kind": "react", "params": params}
        events.register_cancel(job_id)
        threading.Thread(target=_run_react_job, args=(job_id, params), daemon=True).start()
        return self._send({"job_id": job_id, "status": "queued"})

    def _post_swarm(self) -> None:
        params = self._read_json_body()
        job_id = f"swarm_{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}"
        with _JOBS_LOCK:
            _JOBS[job_id] = {"job_id": job_id, "run_id": job_id, "status": "queued",
                             "kind": "swarm", "params": params}
        events.register_cancel(job_id)
        threading.Thread(target=_run_swarm_job, args=(job_id, params), daemon=True).start()
        return self._send({"job_id": job_id, "status": "queued"})

    def _post_react_continue(self) -> None:
        params = self._read_json_body()
        run_id = params.get("run_id")
        if not run_id:
            return self._send({"error": "缺少 run_id"}, code=400)
        with _JOBS_LOCK:
            _JOBS[run_id] = {"job_id": run_id, "run_id": run_id, "status": "queued",
                             "kind": "react-continue", "params": params}
        events.register_cancel(run_id)
        threading.Thread(target=_run_react_continue_job, args=(run_id, params), daemon=True).start()
        return self._send({"run_id": run_id, "status": "queued"})

    def _post_cancel(self) -> None:
        params = self._read_json_body()
        rid = params.get("run_id") or params.get("job_id")
        if not rid:
            return self._send({"error": "缺少 run_id"}, code=400)
        existed = events.request_cancel(rid)   # 仅注册过取消事件的运行可取消
        with _JOBS_LOCK:
            job = _JOBS.get(rid)
            status = job.get("status") if job else None
            # 排队中尚未进入流水线：直接置 cancelled（线程启动后首个 check_cancel 也会安全退出）。
            if job and status == "queued":
                job.update(status="cancelled", finished=_dt.datetime.now().isoformat(timespec="seconds"))
                return self._send({"run_id": rid, "cancelling": True})
        if not job:
            return self._send({"error": "未找到该运行"}, code=404)
        if existed:
            return self._send({"run_id": rid, "cancelling": True})   # 取消标志已置，下一个检查点安全停止
        if status in ("done", "error", "cancelled"):
            return self._send({"run_id": rid, "cancelling": False, "status": status})   # 已结束，无需取消
        # 异常兜底：运行中但取消事件已被清理/未注册（四类任务正常都已 register_cancel，此分支通常不可达）。
        return self._send({"run_id": rid, "cancelling": False, "reason": "未找到可取消的取消事件"})

    def _post_explain(self) -> None:
        params = self._read_json_body()
        q = (params.get("question") or "").strip()
        if not q:
            return self._send({"error": "缺少 question"}, code=400)
        try:
            from alphaforge.kernel.runtime.explain import explain, summarize_artifacts

            cfg = load_config()
            summary = summarize_artifacts(params.get("run_id", ""), params.get("view", ""))
            out = explain(q, params.get("context", ""), provider=cfg.agent.provider,
                          model=cfg.agent.model, artifact_summary=summary)
            return self._send(out)
        except Exception as e:  # noqa: BLE001
            return self._send({"answer": f"解释失败：{e}", "source": "error"}, code=200)

    def _post_advisor_deepen(self) -> None:
        params = self._read_json_body()
        rid = (params.get("run_id") or "").strip()
        if not rid:
            return self._send({"error": "缺少 run_id"}, code=400)
        try:
            review = read_artifact(rid, "advisor_review")
            if not isinstance(review, dict) or review.get("error"):
                return self._send({"error": "该运行无 advisor_review 产物"}, code=404)
            cfg = load_config()
            try:
                from alphaforge.kernel.subagents.advisor import deepen_review_memo
            except Exception:  # noqa: BLE001 —— 模块缺失：退化为离线叙事
                return self._send({"source": "offline",
                                   "narrative": "深化功能不可用（advisor 模块缺失），返回原评审摘要。"}, code=200)
            out = deepen_review_memo(review, provider=cfg.agent.provider, model=cfg.agent.model)
            return self._send(out)
        except Exception as e:  # noqa: BLE001
            return self._send({"source": "error", "narrative": f"深化失败：{e}"}, code=200)

    # ---- DELETE 路由 ----

    def _route_delete(self) -> None:
        path = urlparse(self.path).path
        if path.startswith("/api/jobs/"):
            rid = path[len("/api/jobs/"):].strip("/")
            with _JOBS_LOCK:
                job = _JOBS.get(rid)
                if job is None:
                    return self._send({"error": "未找到该运行"}, code=404)
                if job.get("status") in ("running", "queued"):
                    return self._send({"error": "运行进行中，请先取消再删除"}, code=409)
                _JOBS.pop(rid, None)
            return self._send({"deleted": rid})   # 仅移除内存任务记录，不删磁盘产物（保守）
        return self._send({"error": "unknown endpoint"}, code=404)

    # ---- 静态 GUI ----

    def _serve_static(self, path: str) -> None:
        if not GUI_DIST.exists():
            return self._send({
                "service": "alphaforge",
                "hint": "GUI 未构建。请在 alphaforge/apps/gui 下执行 npm install && npm run build；"
                        "或开发模式 npm run dev（前端默认代理 /api 到本服务）。",
                "api": ["/api/health", "/api/runs", "/api/runs/<id>/<artifact>", "/api/config",
                        "/api/toolkit", "/api/jobs", "POST /api/run", "POST /api/agent-react",
                        "POST /api/swarm", "POST /api/agent-react/continue", "POST /api/jobs/cancel",
                        "POST /api/explain", "POST /api/advisor-deepen", "DELETE /api/jobs/<id>"],
            })
        rel = path.lstrip("/") or "index.html"
        # 解析到 GUI 目录内部，防路径穿越（../ 越出 dist/）。
        try:
            fp = (GUI_DIST / rel).resolve()
            fp.relative_to(GUI_DIST.resolve())
        except (ValueError, OSError):
            fp = GUI_DIST / "index.html"
        if not fp.exists() or fp.is_dir():
            fp = GUI_DIST / "index.html"   # SPA 路由回退
        if not fp.exists():
            return self._send({"error": "index.html 缺失"}, code=404)
        ctype = {"html": "text/html", "js": "application/javascript", "mjs": "application/javascript",
                 "css": "text/css", "json": "application/json", "svg": "image/svg+xml",
                 "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "gif": "image/gif",
                 "ico": "image/x-icon", "woff": "font/woff", "woff2": "font/woff2",
                 "map": "application/json", "txt": "text/plain",
                 }.get(fp.suffix.lstrip(".").lower(), "application/octet-stream")
        charset = "; charset=utf-8" if ctype.startswith("text") or ctype in (
            "application/javascript", "application/json", "image/svg+xml") else ""
        self._send(fp.read_bytes(), ctype=ctype + charset)


def build_httpd(port: int = 8787) -> ThreadingHTTPServer:
    """构造（但不启动）绑定 127.0.0.1 的 ThreadingHTTPServer，便于测试注入。"""
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(port: int = 8787) -> None:
    """启动 API 服务（阻塞，绑定 127.0.0.1:<port>）。"""
    httpd = build_httpd(port)
    log.info("AlphaForge API: http://127.0.0.1:%d  (GET /api/runs, POST /api/run)", port)
    if not GUI_DIST.exists():
        log.info("GUI 未构建；开发模式请在 alphaforge/apps/gui 下 npm run dev。")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        httpd.shutdown()
    finally:
        httpd.server_close()


if __name__ == "__main__":
    serve()
