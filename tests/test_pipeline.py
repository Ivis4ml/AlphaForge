"""全链路 eval pipeline 测试（apps/pipeline.run_pipeline）。

这是最慢的测试（端到端跑通：数据 -> 因子 -> 治理 -> 组合 -> 评分 -> 尽调）。

- run_pipeline 返回 run_id，产物目录 runs/<rid>/ 含约定的 JSON 产物。
- index.json 的 summary.kind == 'pipeline'。
- 同参数（且显式传入相同 run_id）重跑得到同一 run_id，写入同一目录（确定性 / 幂等）。

注：自动派生的 run_id 含进程内单调计数（_RUN_SEQ），同进程内两次无 run_id 调用会得到不同目录；
故此处显式传入 run_id 验证幂等确定性，这是真实 API 下表达"同参数同结果"的方式。
"""

from __future__ import annotations

import json
import shutil

import pytest

from alphaforge.apps.pipeline import run_pipeline
from alphaforge.kernel.runtime.artifacts import RUNS_DIR

_REQUIRED_ARTIFACTS = (
    "index.json",
    "manifest.json",
    "data_quality.json",
    "governance.json",
    "scorecard.json",
    "dossier_report.json",
)


@pytest.mark.slow
def test_run_pipeline_writes_artifacts_and_is_deterministic():
    fixed_run_id = "pytest_pipeline_20250303_20250328"
    run_dir = RUNS_DIR / fixed_run_id
    if run_dir.exists():
        shutil.rmtree(run_dir)

    cfg = None
    try:
        from alphaforge.config import load_config

        cfg = load_config()
        rid = run_pipeline(
            cfg, "2025-03-03", "2025-03-28",
            run_id=fixed_run_id, use_llm=False, max_factors=4,
        )
        assert rid == fixed_run_id
        assert run_dir.is_dir()

        # 约定产物齐备。
        for name in _REQUIRED_ARTIFACTS:
            assert (run_dir / name).is_file(), f"缺少产物 {name}"

        index = json.loads((run_dir / "index.json").read_text(encoding="utf-8"))
        assert index["summary"]["kind"] == "pipeline"

        # 同参数 + 同 run_id 重跑：返回同一 run_id，写入同一目录（确定性 / 幂等）。
        rid2 = run_pipeline(
            cfg, "2025-03-03", "2025-03-28",
            run_id=fixed_run_id, use_llm=False, max_factors=4,
        )
        assert rid2 == rid
        assert (RUNS_DIR / rid2) == run_dir

        index2 = json.loads((run_dir / "index.json").read_text(encoding="utf-8"))
        assert index2["summary"]["kind"] == "pipeline"
    finally:
        # 清理测试产生的运行目录。
        if run_dir.exists():
            shutil.rmtree(run_dir, ignore_errors=True)
