"""运行产物的读写（GUI 数据契约）。

每个 run 落在 runs/<run_id>/，含：
  manifest.json · data_quality.json · factors.json · single_factor.json · market_state.json ·
  governance.json · agent_search.json · experiments/{exp1..exp4}.json · ablation.json · index.json
每个产物都是一个 JSON 文件；index.json 持有 summary 摘要 + artifacts 产物清单（GUI 消费此契约）。
所有图表数字均由真实分钟数据算出；设计文档无实测值。
"""

from __future__ import annotations

from pathlib import Path

from alphaforge.config import DATA_HOME
from alphaforge.core.utils import clean_floats, read_json, write_json

# 运行产物写到可写工作区（打包态为 ~/AlphaForge，开发态为仓库根）。
RUNS_DIR = DATA_HOME / "runs"


class RunWriter:
    def __init__(self, run_id: str, base_dir: str | Path | None = None):
        self.run_id = run_id
        base = Path(base_dir) if base_dir is not None else RUNS_DIR
        self.dir = base / run_id
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "experiments").mkdir(exist_ok=True)

    def write(self, name: str, obj) -> None:
        write_json(self.dir / f"{name}.json", clean_floats(obj))

    def write_experiment(self, name: str, obj) -> None:
        write_json(self.dir / "experiments" / f"{name}.json", clean_floats(obj))

    def write_index(self, index: dict) -> None:
        write_json(self.dir / "index.json", clean_floats(index))


def list_runs(base_dir: str | Path | None = None) -> list[dict]:
    runs_dir = Path(base_dir) if base_dir is not None else RUNS_DIR
    if not runs_dir.exists():
        return []
    out = []
    for d in runs_dir.iterdir():
        idx = d / "index.json"
        if idx.exists():
            try:
                meta = read_json(idx)
                out.append({"run_id": d.name, **meta.get("summary", {}), "created": meta.get("created"),
                            "has_events": (d / "events.jsonl").exists()})
            except Exception:  # noqa: BLE001
                out.append({"run_id": d.name, "has_events": (d / "events.jsonl").exists()})
    # 按创建时间倒序（ISO 字符串可直接比较）；无时间者置后。带事件流的运行优先于旧运行。
    out.sort(key=lambda r: (r.get("has_events", False), r.get("created") or ""), reverse=True)
    return out


import re as _re
_RUN_ID_RE = _re.compile(r"^[A-Za-z0-9_\-]+$")           # run_id 严格白名单（无路径分隔符）
_NAME_RE = _re.compile(r"^[A-Za-z0-9_\-/]+$")            # name 允许一层子目录（experiments/exp1），但不得含 ..


def read_artifact(run_id: str, name: str, base_dir: str | Path | None = None):
    # run_id/name 经客户端传入（/api/explain、/api/runs/<id>/<artifact>），白名单校验防路径穿越（../ 越出 runs/）
    if (not run_id or not _RUN_ID_RE.match(run_id)
            or not name or not _NAME_RE.match(name) or ".." in name):
        return None
    runs_dir = Path(base_dir) if base_dir is not None else RUNS_DIR
    p = runs_dir / run_id / f"{name}.json"
    if not p.exists():
        p = runs_dir / run_id / "experiments" / f"{name}.json"
    if not p.exists():
        return None
    return read_json(p)
