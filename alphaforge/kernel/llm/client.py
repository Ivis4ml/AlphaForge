"""provider-agnostic LLM 客户端（技术规格：去 vendor 硬编码，只描述角色）。

支持：
- claude_cli：shell 调用本机 `claude -p`（Claude Code 订阅鉴权，**无需 API key**）。默认。
- anthropic / openai / deepseek：经环境变量 key 调 HTTP API。
- offline：返回 None，由调用方走离线确定性回退。

claude_cli 在中性临时目录运行，避免把项目 CLAUDE.md 当作 agent 系统上下文（参考 LBG-Agent 实现）。
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import shutil

from alphaforge.config import PROJECT_ROOT
from alphaforge.core.utils import get_logger
from alphaforge.kernel.llm.sealed_cli import _claude_cli

log = get_logger("alphaforge.kernel.llm.client")

# ---- 双轨 LLM（B-3）：explore 实跑并写缓存 / replay 只读缓存（确定可复现，不发起实时调用）/ auto 命中即取否则实跑并写 ----
_VALID_MODES = ("explore", "replay", "auto")
_LLM_MODE = os.environ.get("ALPHAFORGE_LLM_MODE", "auto")
_CACHE_DIR = PROJECT_ROOT / ".llm_cache"
_CACHE_STATS = {"hit": 0, "miss": 0, "live": 0, "write": 0}


def set_llm_mode(mode: str) -> None:
    global _LLM_MODE
    if mode in _VALID_MODES:
        _LLM_MODE = mode


def get_llm_mode() -> str:
    return _LLM_MODE


def cache_stats() -> dict:
    return {"mode": _LLM_MODE, **_CACHE_STATS}


def _cache_key(provider: str, model: str, system: str, prompt: str) -> str:
    raw = "\x00".join([provider, model or "", system or "", prompt])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _cache_get(key: str) -> str | None:
    fp = _CACHE_DIR / f"{key}.json"
    if not fp.exists():
        return None
    try:
        return json.loads(fp.read_text(encoding="utf-8")).get("response")
    except Exception:  # noqa: BLE001
        return None


def _cache_put(key: str, response: str, meta: dict) -> None:
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        (_CACHE_DIR / f"{key}.json").write_text(
            json.dumps({"response": response, "created": _dt.datetime.now().isoformat(timespec="seconds"), **meta},
                       ensure_ascii=False), encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        log.warning("写 LLM 缓存失败：%s", e)


_ENDPOINTS = {
    "anthropic": ("https://api.anthropic.com/v1/messages", "ANTHROPIC_API_KEY"),
    "openai": ("https://api.openai.com/v1/chat/completions", "OPENAI_API_KEY"),
    "deepseek": ("https://api.deepseek.com/v1/chat/completions", "DEEPSEEK_API_KEY"),
}


def available(provider: str) -> bool:
    if provider == "offline":
        return False
    if provider == "claude_cli":
        return shutil.which("claude") is not None
    ep = _ENDPOINTS.get(provider)
    return bool(ep and os.environ.get(ep[1]))


def complete(prompt: str, system: str = "", provider: str = "claude_cli", model: str = "",
             timeout: int = 180) -> str | None:
    """返回模型文本输出；不可用或失败时返回 None（调用方回退离线模板）。

    双轨缓存（B-3）：replay/auto 先查缓存；replay 未命中直接返回 None（确定可复现，不发起实时调用）；
    explore/auto 实跑后写缓存。缓存键 = sha1(provider+model+system+prompt)。
    """
    mode = _LLM_MODE
    key = _cache_key(provider, model or "", system, prompt)
    if mode in ("replay", "auto"):
        cached = _cache_get(key)
        if cached is not None:
            _CACHE_STATS["hit"] += 1
            return cached
        if mode == "replay":
            _CACHE_STATS["miss"] += 1
            return None   # 重放轨：缺缓存即视为不可用，交由调用方走离线确定性回退
        _CACHE_STATS["miss"] += 1
    out = _live_complete(prompt, system, provider, model, timeout)
    if out is not None:
        _CACHE_STATS["live"] += 1
        if mode in ("explore", "auto"):
            _cache_put(key, out, {"provider": provider, "model": model or ""})
            _CACHE_STATS["write"] += 1
    return out


def _live_complete(prompt: str, system: str, provider: str, model: str, timeout: int) -> str | None:
    """实际发起一次 LLM 调用（无缓存）。不可用或失败返回 None。"""
    if not available(provider):
        return None
    try:
        if provider == "claude_cli":
            return _claude_cli(prompt, system, model or "claude-sonnet-4-6", timeout)
        import requests  # 延迟导入：离线环境（无 requests）仍可 import 本模块

        url, key_env = _ENDPOINTS[provider]
        key = os.environ[key_env]
        if provider == "anthropic":
            r = requests.post(
                url,
                headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                json={"model": model or "claude-sonnet-4-6", "max_tokens": 2000,
                      "system": system, "messages": [{"role": "user", "content": prompt}]},
                timeout=timeout,
            )
            r.raise_for_status()
            return r.json()["content"][0]["text"]
        r = requests.post(
            url,
            headers={"Authorization": f"Bearer {key}", "content-type": "application/json"},
            json={"model": model or ("gpt-4o" if provider == "openai" else "deepseek-chat"),
                  "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                  "temperature": 0.4},
            timeout=timeout,
        )
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]
    except Exception as e:  # noqa: BLE001
        log.warning("LLM 调用失败(%s)，回退离线模板：%s", provider, e)
        return None


def parse_specs(text: str) -> list[dict]:
    """从模型输出中解析 JSON 因子规格列表，尽量容错（围栏 / 单对象 / 包裹键 / NDJSON）。"""
    if not text:
        return []
    t = text.strip()
    # 去 markdown 围栏
    if "```" in t:
        import re

        m = re.search(r"```(?:json)?\s*(.*?)```", t, re.DOTALL)
        if m:
            t = m.group(1).strip()

    def _as_list(obj):
        if isinstance(obj, list):
            return [x for x in obj if isinstance(x, dict)]
        if isinstance(obj, dict):
            # 常见包裹：{"candidates":[...]} / {"factors":[...]} / {"specs":[...]} / {"items":[...]}
            for key in ("candidates", "factors", "specs", "items", "list", "data"):
                v = obj.get(key)
                if isinstance(v, list):
                    return [x for x in v if isinstance(x, dict)]
            return [obj]   # 单个对象当作单条候选
        return []

    # 1) 整段直接解析（数组或对象）
    try:
        return _as_list(json.loads(t))
    except json.JSONDecodeError:
        pass
    # 2) 截取最外层数组
    s, e = t.find("["), t.rfind("]")
    if s >= 0 and e > s:
        try:
            return _as_list(json.loads(t[s : e + 1]))
        except json.JSONDecodeError:
            pass
    # 3) 截取最外层对象
    s, e = t.find("{"), t.rfind("}")
    if s >= 0 and e > s:
        try:
            return _as_list(json.loads(t[s : e + 1]))
        except json.JSONDecodeError:
            pass
    # 4) NDJSON：逐行对象
    out = []
    for line in t.splitlines():
        line = line.strip().rstrip(",")
        if line.startswith("{") and line.endswith("}"):
            try:
                o = json.loads(line)
                if isinstance(o, dict):
                    out.append(o)
            except json.JSONDecodeError:
                continue
    return out
