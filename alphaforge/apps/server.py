"""stdlib HTTP API + 静态 GUI 托管（apps 层，可 import 全部下层；离线、无外部依赖）。

结构移植自 A 股 ``mfa/api/server.py``：``ThreadingHTTPServer`` + 单一 ``BaseHTTPRequestHandler``，
后台线程跑 ``run_pipeline`` / ``run_react``，事件流经 ``runs/<id>/events.jsonl`` 增量轮询；按 AlphaForge
新分层重接到 ``alphaforge.apps.pipeline`` / ``alphaforge.kernel.runtime`` / ``alphaforge.providers``。

路由（GUI 数据契约，逐一对应见各 do_GET / do_POST 分支）：
  GET  /api/health                          服务存活 + 版本
  GET  /api/config                          当前口径配置快照
  GET  /api/runs                            运行列表（磁盘 index.json + 在途 job 合并）
  GET  /api/runs/<id>/index                 该运行 index.json
  GET  /api/runs/<id>/artifact/<name>       该运行某产物 JSON（白名单防路径穿越）
  GET  /api/runs/<id>/events?since=N         事件流增量
  GET  /api/skills                          一方技能清单
  GET  /api/toolkit                         工具登记 + 口径 + LLM 缓存统计
  GET  /api/minute?symbol=&date=             单股单日分钟 bar
  GET  /api/fear-greed?start=&end=           Fear&Greed 指数（基于新建面板）
  POST /api/run                             触发全链路 pipeline（后台线程）
  POST /api/agent-react                     触发单票 ReAct 研究（后台线程）
  POST /api/jobs/cancel                     协作式取消某运行
  GET  /api/jobs                            在途/历史任务状态
  其余路径                                   回退到 ``apps/gui/`` 静态资源，缺失时返回 API 提示。

设计要点：
- 仅绑定 127.0.0.1（本机离线）；纯 stdlib（``http.server``），无 flask / fastapi。
- 请求处理永不崩溃：每个分支包在 try/except，异常转 JSON 错误（``_safe_send``）。
- 异步任务：模块级 ``_JOBS`` + ``_run_job`` 线程包装，状态机 queued→running→done/error/cancelled；
  EventSink 由 ``run_pipeline`` / ``run_react`` 内部建立（此处不重复建），仅在起线程前
  ``register_cancel`` 杜绝"提交即取消"竞态。
- 可复现 run_id：未显式给出时由下层（pipeline）按区间端点 + 进程计数派生。
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from alphaforge import __version__ as _PKG_VERSION
from alphaforge.config import PROJECT_ROOT, load_config
from alphaforge.core.utils import clean_floats, get_logger
from alphaforge.kernel.io import events
from alphaforge.kernel.io.events import read_events, request_cancel
from alphaforge.kernel.runtime.artifacts import RUNS_DIR, list_runs, read_artifact

log = get_logger("alphaforge.apps.server")

# 静态 GUI 目录（构建产物或源文件均可放此处）。打包态资源解包在 PROJECT_ROOT(=_MEIPASS)，
# 也可由 ALPHAFORGE_GUI_DIST 显式覆盖（Electron 壳注入）。
GUI_DIR = Path(os.environ.get("ALPHAFORGE_GUI_DIST") or (PROJECT_ROOT / "alphaforge" / "apps" / "gui"))

# 产物名白名单（路径穿越安全）：仅这些 name 可经 /api/runs/<id>/artifact/<name> 读取。
ARTIFACT_WHITELIST = frozenset({
    "manifest", "data_quality", "data_freshness", "factors", "single_factor",
    "governance", "significance", "portfolio", "market_state", "alpha_beta",
    "scorecard", "discovery", "factor_combo", "candidate_comparison",
    "factor_export", "dossier_report", "advisor_review", "news_digest", "fear_greed",
    "react_run",
})

# 异步任务表（job_id -> 状态 dict）：状态机 queued→running→done/error/cancelled。
_JOBS: dict[str, dict] = {}
_JOBS_LOCK = threading.Lock()

# Fear&Greed 用面板缓存（按 (start, end) 缓存 fear_greed_index 结果，避免重复建面板）。
_FG_CACHE: dict[tuple[str, str], dict] = {}
_FG_LOCK = threading.Lock()

_MIME = {
    "html": "text/html; charset=utf-8",
    "js": "application/javascript; charset=utf-8",
    "mjs": "application/javascript; charset=utf-8",
    "css": "text/css; charset=utf-8",
    "json": "application/json; charset=utf-8",
    "svg": "image/svg+xml; charset=utf-8",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "gif": "image/gif",
    "ico": "image/x-icon",
    "woff": "font/woff",
    "woff2": "font/woff2",
    "map": "application/json; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
}


# ===========================================================================
# 异步任务线程包装（EventSink / set_current_run / clear_cancel 均由下层入口处理）
# ===========================================================================


def _set_status(job_id: str, **fields) -> None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if job is not None:
            job.update(fields)


def _run_pipeline_job(job_id: str, params: dict) -> None:
    """后台跑 run_pipeline。EventSink 由 run_pipeline 内部建立（run_id == job_id）。"""
    from alphaforge.apps.pipeline import run_pipeline

    _set_status(job_id, status="running", started=_dt.datetime.now().isoformat(timespec="seconds"))
    try:
        cfg = load_config(params.get("config"))
        max_factors = params.get("max_factors")
        run_id = run_pipeline(
            cfg,
            params.get("start", "2025-06-01"),
            params.get("end", "2025-08-31"),
            symbols=params.get("symbols"),
            run_id=job_id,
            max_factors=int(max_factors) if max_factors is not None else None,
            with_experiments=bool(params.get("with_experiments", False)),
            use_llm=bool(params.get("use_llm", False)),
            with_sentiment=bool(params.get("with_sentiment", True)),
        )
        _set_status(job_id, status="done", run_id=run_id,
                    finished=_dt.datetime.now().isoformat(timespec="seconds"))
    except events.RunCancelled:
        _set_status(job_id, status="cancelled",
                    finished=_dt.datetime.now().isoformat(timespec="seconds"))
    except Exception as e:  # noqa: BLE001
        log.exception("pipeline job 失败")
        _set_status(job_id, status="error", error=str(e),
                    finished=_dt.datetime.now().isoformat(timespec="seconds"))
    finally:
        events.clear_cancel(job_id)


def _run_react_job(job_id: str, params: dict) -> None:
    """后台跑 run_react（单票 ReAct）。EventSink 由 run_react 内部建立（run_id == job_id）。"""
    from alphaforge.kernel.runtime.react_agent import run_react

    _set_status(job_id, status="running", started=_dt.datetime.now().isoformat(timespec="seconds"))
    try:
        cfg = load_config(params.get("config"))
        run_id = run_react(
            cfg,
            params.get("symbol", "AAPL"),
            params.get("task", "研究该股分钟线，判断短周期动量/反转机会，输出可回测、可解释、可风控的日内策略草案"),
            params.get("start", "2025-06-01"),
            params.get("end", "2025-07-31"),
            run_id=job_id,
            use_llm=bool(params.get("use_llm", False)),
            model=params.get("model"),
        )
        _set_status(job_id, status="done", run_id=run_id,
                    finished=_dt.datetime.now().isoformat(timespec="seconds"))
    except events.RunCancelled:
        _set_status(job_id, status="cancelled",
                    finished=_dt.datetime.now().isoformat(timespec="seconds"))
    except Exception as e:  # noqa: BLE001
        log.exception("react job 失败")
        _set_status(job_id, status="error", error=str(e),
                    finished=_dt.datetime.now().isoformat(timespec="seconds"))
    finally:
        events.clear_cancel(job_id)


# ===========================================================================
# 请求处理器
# ===========================================================================


class Handler(BaseHTTPRequestHandler):
    server_version = "AlphaForge-HTTP/0.1"

    def log_message(self, *args) -> None:  # 静音默认访问日志
        pass

    # ---- 低层响应 ----

    def _send(self, obj, code: int = 200, ctype: str = "application/json; charset=utf-8") -> None:
        body = obj if isinstance(obj, (bytes, bytearray)) else \
            json.dumps(clean_floats(obj), ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0) or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length) or b"{}"
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return data if isinstance(data, dict) else {}

    @staticmethod
    def _symbols(params: dict):
        sy = params.get("symbols")
        if sy is None:
            return None
        if isinstance(sy, str):
            sy = [s.strip() for s in sy.split(",") if s.strip()]
        return [str(s).strip() for s in sy] or None

    # ---- HTTP 动词 ----

    def do_OPTIONS(self) -> None:
        self._send(b"", code=204, ctype="text/plain")

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        try:
            self._route_get()
        except Exception as e:  # noqa: BLE001
            log.exception("GET 处理异常")
            self._send({"error": str(e)}, code=500)

    def do_POST(self) -> None:
        try:
            self._route_post()
        except Exception as e:  # noqa: BLE001
            log.exception("POST 处理异常")
            self._send({"error": str(e)}, code=500)

    # ---- GET 路由 ----

    def _route_get(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parsed.query

        if path == "/api/health":
            return self._send({"ok": True, "service": "alphaforge", "version": _PKG_VERSION})
        if path == "/api/config":
            return self._send(self._config())
        if path == "/api/runs":
            return self._send(self._runs_with_jobs())
        if path == "/api/skills":
            return self._send(self._skills())
        if path == "/api/toolkit":
            return self._send(self._toolkit())
        if path == "/api/jobs":
            with _JOBS_LOCK:
                return self._send(list(_JOBS.values()))
        if path == "/api/minute":
            return self._minute(query)
        if path == "/api/fear-greed":
            return self._fear_greed(query)
        if path.startswith("/api/runs/"):
            return self._runs_subpath(path[len("/api/runs/"):], query)
        if path.startswith("/api/"):
            return self._send({"error": f"unknown endpoint: {path}"}, code=404)
        return self._serve_static(path)

    def _runs_subpath(self, rest: str, query: str) -> None:
        parts = rest.split("/")
        run_id = parts[0] if parts else ""
        if not run_id:
            return self._send({"error": "缺少 run_id"}, code=400)
        # /api/runs/<id>/index
        if len(parts) == 2 and parts[1] == "index":
            idx = read_artifact(run_id, "index")
            return self._send(idx if idx is not None else {"error": "not found"},
                              code=200 if idx is not None else 404)
        # /api/runs/<id>/events?since=N
        if len(parts) == 2 and parts[1] == "events":
            return self._events(run_id, query)
        # /api/runs/<id>/artifact/<name>
        if len(parts) == 3 and parts[1] == "artifact":
            name = parts[2]
            if name not in ARTIFACT_WHITELIST:
                return self._send({"error": f"未授权的产物名: {name}"}, code=404)
            art = read_artifact(run_id, name)
            return self._send(art if art is not None else {"error": "not found"},
                              code=200 if art is not None else 404)
        return self._send({"error": f"unknown runs subpath: {rest}"}, code=404)

    # ---- GET 各端点实现 ----

    def _config(self) -> dict:
        cfg = load_config()
        return {
            "caliber_version": cfg.caliber_version,
            "market_id": cfg.market.market_id,
            "resolution": cfg.resolution,
            "benchmark": cfg.market.benchmark,
            "buy_times": cfg.backtest.buy_times(cfg.resolution),
            "top_quantiles": cfg.backtest.top_quantiles,
            "model": cfg.agent.model,
            "react_model": cfg.agent.react_model,
            "fear_greed_enabled": bool(getattr(cfg.sentiment, "fear_greed", True)),
            "sentiment_sources": list(getattr(cfg.sentiment, "sources", [])),
        }

    def _runs_with_jobs(self) -> list[dict]:
        """合并已完成运行（磁盘 index.json）与在途任务（_JOBS：running/queued/error/cancelled）。

        运行中的 run 尚无 index.json，只列磁盘会漏掉它；此处把在途任务合并进来并标 status，
        使其可在 GUI 运行选择器中被选回并显示实时状态。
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
                # 已写盘但任务仍登记：以任务状态为准（覆盖磁盘 done）。
                existing["status"] = status
                if status in ("running", "queued"):
                    existing["running"] = True
                continue
            if status not in ("running", "queued", "error", "cancelled"):
                continue
            params = job.get("params") or {}
            rng = [params.get("start"), params.get("end")] if params.get("start") else None
            kind = job.get("kind", "pipeline")
            label = {"react": "研究", "pipeline": "全链路"}.get(kind, kind)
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
        # 在途任务优先：即便 index.json 已存在也视为未完成（续跑等场景）。
        if status in ("running", "queued"):
            done = False
        elif status in ("done", "error", "cancelled"):
            done = True   # cancelled 是终止态，否则前端轮询不停止。
        else:
            done = has_index
        last_seq = evs[-1]["seq"] if evs else since
        return self._send({"events": evs, "done": done, "status": status, "last_seq": last_seq})

    def _skills(self) -> list[dict]:
        from alphaforge.kernel.skills import SkillRegistry, load_first_party

        try:
            reg = load_first_party(SkillRegistry())
        except Exception as e:  # noqa: BLE001
            log.warning("加载一方技能失败：%s", e)
            return []
        out = []
        for d in reg.descriptors():
            out.append({
                "name": d.name,
                "kind": d.kind,
                "owner": d.owner,
                "touches_sealed": d.touches_sealed,
                "counts_dsr": bool(d.counts_dsr),
                "description": d.description,
            })
        out.sort(key=lambda s: s["name"])
        return out

    def _toolkit(self) -> dict:
        from alphaforge.kernel import llm
        from alphaforge.kernel.runtime.toolkit import TOOL_REGISTRY, caliber

        cfg = load_config()
        return {"tools": list(TOOL_REGISTRY), "caliber": caliber(cfg), "llm_cache": llm.cache_stats()}

    def _minute(self, query: str) -> None:
        q = parse_qs(query)
        symbol = (q.get("symbol", [""])[0] or "").strip()
        date = (q.get("date", [""])[0] or "").strip()
        if not symbol or not date:
            return self._send({"error": "需要 symbol 与 date 参数"}, code=400)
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
        cols = [c for c in ["minute", "open", "high", "low", "close", "volume"] if c in sub.columns]
        bars = sub[cols].to_dict("records")
        return self._send({"symbol": symbol, "date": date, "bars": clean_floats(bars)})

    def _fear_greed(self, query: str) -> None:
        q = parse_qs(query)
        start = (q.get("start", [""])[0] or "").strip()
        end = (q.get("end", [start])[0] or start).strip()
        if not start:
            return self._send({"error": "需要 start（end 可选，默认同 start）参数"}, code=400)
        key = (start, end)
        with _FG_LOCK:
            cached = _FG_CACHE.get(key)
        if cached is not None:
            return self._send(cached)
        from alphaforge.providers.data.panel import build_panel
        from alphaforge.providers.sentiment.fear_greed import fear_greed_index

        cfg = load_config()
        panel, _meta = build_panel(cfg, start, end, use_cache=True)
        if panel is None or panel.empty:
            return self._send({"available": False, "range": [start, end],
                               "error": "区间内无面板数据"}, code=404)
        fg = fear_greed_index(panel, benchmark_symbol=cfg.market.benchmark)
        with _FG_LOCK:
            _FG_CACHE[key] = fg
        return self._send(fg)

    # ---- POST 路由 ----

    def _route_post(self) -> None:
        path = urlparse(self.path).path
        if path == "/api/run":
            return self._post_run()
        if path == "/api/agent-react":
            return self._post_react()
        if path == "/api/jobs/cancel":
            return self._post_cancel()
        return self._send({"error": f"unknown endpoint: {path}"}, code=404)

    def _post_run(self) -> None:
        params = self._read_json_body()
        if "symbols" in params:
            params["symbols"] = self._symbols(params)
        job_id = f"run_{_dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
        with _JOBS_LOCK:
            _JOBS[job_id] = {"job_id": job_id, "run_id": job_id, "status": "queued",
                             "kind": "pipeline", "params": params}
        events.register_cancel(job_id)   # 起线程前注册，杜绝"提交即取消"竞态。
        threading.Thread(target=_run_pipeline_job, args=(job_id, params), daemon=True).start()
        return self._send({"job_id": job_id, "run_id": job_id, "status": "queued"})

    def _post_react(self) -> None:
        params = self._read_json_body()
        job_id = f"react_{_dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
        with _JOBS_LOCK:
            _JOBS[job_id] = {"job_id": job_id, "run_id": job_id, "status": "queued",
                             "kind": "react", "params": params}
        events.register_cancel(job_id)
        threading.Thread(target=_run_react_job, args=(job_id, params), daemon=True).start()
        return self._send({"job_id": job_id, "run_id": job_id, "status": "queued"})

    def _post_cancel(self) -> None:
        params = self._read_json_body()
        rid = params.get("run_id") or params.get("job_id")
        if not rid:
            return self._send({"error": "缺少 run_id"}, code=400)
        existed = request_cancel(rid)
        with _JOBS_LOCK:
            job = _JOBS.get(rid)
            status = job.get("status") if job else None
            # 排队中尚未进入流水线：直接置 cancelled（线程启动后首个 check_cancel 也会安全退出）。
            if job and status == "queued":
                job.update(status="cancelled", finished=_dt.datetime.now().isoformat(timespec="seconds"))
        return self._send({"run_id": rid, "cancelling": bool(existed or (job and status == "queued"))})

    # ---- 静态 GUI ----

    def _serve_static(self, path: str) -> None:
        if not GUI_DIR.exists():
            return self._send({
                "service": "alphaforge",
                "hint": "GUI 未部署。把前端静态资源放在 alphaforge/apps/gui/（index.html + assets）。",
                "api": [
                    "GET /api/health", "GET /api/config", "GET /api/runs",
                    "GET /api/runs/<id>/index", "GET /api/runs/<id>/artifact/<name>",
                    "GET /api/runs/<id>/events?since=N", "GET /api/skills", "GET /api/toolkit",
                    "GET /api/minute?symbol=&date=", "GET /api/fear-greed?start=&end=",
                    "POST /api/run", "POST /api/agent-react", "POST /api/jobs/cancel", "GET /api/jobs",
                ],
            })
        rel = path.lstrip("/") or "index.html"
        # 解析到 GUI 目录内部，防路径穿越（../ 越出 gui/）。
        try:
            fp = (GUI_DIR / rel).resolve()
            fp.relative_to(GUI_DIR.resolve())
        except (ValueError, OSError):
            fp = GUI_DIR / "index.html"
        if not fp.exists() or fp.is_dir():
            fp = GUI_DIR / "index.html"   # SPA 回退
        if not fp.exists():
            return self._send({"error": "index.html 缺失"}, code=404)
        ctype = _MIME.get(fp.suffix.lstrip(".").lower(), "application/octet-stream")
        self._send(fp.read_bytes(), ctype=ctype)


def build_httpd(port: int = 8787) -> ThreadingHTTPServer:
    """构造（但不启动）绑定 127.0.0.1 的 ThreadingHTTPServer，便于测试注入。"""
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(port: int = 8787) -> None:
    """启动 API 服务（阻塞，绑定 127.0.0.1:<port>）。"""
    httpd = build_httpd(port)
    log.info("AlphaForge API: http://127.0.0.1:%d  (GET /api/health, POST /api/run)", port)
    if not GUI_DIR.exists():
        log.info("GUI 未部署；非 /api 路径将返回 API 提示。把前端放在 %s。", GUI_DIR)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        httpd.shutdown()
    finally:
        httpd.server_close()


if __name__ == "__main__":
    serve()
