"""封闭（sealed）``claude -p`` 子进程运行器。

派遣 LLM 在一个中性临时目录中以纯文本生成器身份运行：禁用一切文件 / 执行类工具
（Bash / Read / Write / Edit / WebFetch / WebSearch / Glob / Grep / NotebookEdit），
也禁用斜杠命令。因此模型无法读取 sealed 段或项目内任意文件，也无法触发代码执行，
仅能基于提示词进行推理与工具选择，确保密封评估隔离（sandbox / sealed isolation）。

中性目录避免把项目的 CLAUDE.md 当作 agent 系统上下文污染（参考 LBG-Agent 实现）。
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time

from alphaforge.core.utils import get_logger

log = get_logger("alphaforge.kernel.llm.sealed_cli")

# claude -p 稳定标志（参考 LBG-Agent）。禁用文件/执行类工具：编辑器是纯文本生成器，
# 无法读取 sealed 段或任何文件，确保密封评估隔离（审查发现修复）。
_CLAUDE_FLAGS = (
    "--disable-slash-commands",
    "--disallowed-tools", "Bash", "Read", "Write", "Edit", "WebFetch", "WebSearch", "Glob", "Grep", "NotebookEdit",
    "--permission-mode", "default",
)
_TRANSIENT = ("rate limit", "Rate limit", "overloaded", "Overloaded", "Credit balance is too low")


def _claude_cli(prompt: str, system: str, model: str, timeout: int, max_retries: int = 3) -> str | None:
    cwd = os.path.join(tempfile.gettempdir(), "alphaforge_claude_cli_neutral")
    os.makedirs(cwd, exist_ok=True)
    cmd = ["claude", "-p", "--output-format", "json", "--model", model]
    if system:
        cmd += ["--system-prompt", system]
    cmd += [*_CLAUDE_FLAGS, prompt]
    for attempt in range(1, max_retries + 1):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            log.warning("claude -p 超时(%ds)，第 %d/%d 次", timeout, attempt, max_retries)
            if attempt < max_retries:
                time.sleep(20 * attempt)
                continue
            return None
        except FileNotFoundError:
            # 无 claude 二进制（离线环境）：诚实降级为不可用，不抛出。
            log.warning("未找到 claude 可执行文件，离线降级")
            return None
        payload = None
        if r.stdout:
            try:
                payload = json.loads(r.stdout)
            except json.JSONDecodeError:
                payload = None
        err = ""  # 用完整错误文本判断 transient，避免截断丢失关键词
        if payload is not None and payload.get("is_error"):
            err = str(payload.get("result") or payload.get("api_error_status") or "")
        elif r.returncode != 0:
            err = r.stderr or r.stdout or ""
        if err and any(s in err for s in _TRANSIENT) and attempt < max_retries:
            time.sleep(20 * attempt)
            continue
        if payload is not None and isinstance(payload.get("result"), str) and not payload.get("is_error"):
            out = payload["result"]
            if not out.strip():
                log.warning("claude -p 返回空结果")
                return None
            return out
        log.warning("claude -p 失败：rc=%d err=%s", r.returncode, err[:200])
        return None
    return None
