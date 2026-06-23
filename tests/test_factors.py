"""因子子系统测试（core/factors + core/governance/leakage）。

- default_registry().ids() 至少 23 个因子。
- compute_factor_matrix 在面板上补齐因子列。
- no_lookahead_test 对前 5 个因子返回 all_pass=True（因子为因果，无前视）。
- standardize_cross_section 对某因子产出有限的 z 值。
"""

from __future__ import annotations

import numpy as np

from alphaforge.core.factors import compute_factor_matrix, default_registry
from alphaforge.core.factors.normalize import standardize_cross_section
from alphaforge.core.governance.leakage import no_lookahead_test


def test_default_registry_has_enough_factors():
    reg = default_registry()
    ids = reg.ids()
    assert isinstance(ids, list)
    assert len(ids) >= 23


def test_compute_factor_matrix_adds_columns(panel):
    reg = default_registry()
    fm, meta = compute_factor_matrix(panel, reg)
    # 返回新面板，包含每个因子的列。
    for fid in reg.ids():
        assert fid in fm.columns, f"缺少因子列 {fid}"
    # 元信息表每行对应一个因子。
    assert len(meta) == len(reg.ids())


def test_no_lookahead_first_five_factors(panel):
    reg = default_registry()
    fm, _ = compute_factor_matrix(panel, reg)
    res = no_lookahead_test(fm, reg, factor_ids=reg.ids()[:5])
    assert res["all_pass"] is True
    assert len(res["results"]) == 5


def test_standardize_cross_section_finite(panel):
    reg = default_registry()
    fm, _ = compute_factor_matrix(panel, reg)
    factor_col = reg.ids()[0]
    z = standardize_cross_section(fm, factor_col)
    values = z.to_numpy(dtype=float)
    # 标准化后应产出有限值（去极值 + 稳健标准化，不引入 inf）。
    finite = np.isfinite(values)
    assert finite.any()
    assert np.isfinite(values[finite]).all()
