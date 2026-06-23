"""治理护栏测试（core/governance/gates + kernel/guardrails）。

- deflated_sharpe(...)['pass'] 为 bool。
- bh_fdr([...])['n_significant'] >= 1。
- SealedOnceLedger：首次 consume True，二次抛 SealedViolation；同文件新实例可见 was_consumed True（跨实例持久化）。
- KernelGate.require：scope 不符抛 CapabilityDenied。
- hard_gate：签名中无 threshold 参数（内省），返回 verdict dict。
"""

from __future__ import annotations

import inspect

import pytest

from alphaforge.core.governance.gates import bh_fdr, deflated_sharpe
from alphaforge.kernel.guardrails import (
    CapabilityDenied,
    KernelGate,
    SealedOnceLedger,
    SealedViolation,
)
from alphaforge.kernel.guardrails.gates import hard_gate


def test_deflated_sharpe_pass_is_bool():
    res = deflated_sharpe(2.0, 200, 100)
    assert "pass" in res
    assert isinstance(res["pass"], bool)


def test_bh_fdr_significant_count():
    res = bh_fdr([0.001, 0.02, 0.5])
    assert "n_significant" in res
    assert res["n_significant"] >= 1


def test_sealed_once_ledger_consume_and_persist(tmp_path):
    ledger_path = tmp_path / "sealed_ledger.json"
    ledger = SealedOnceLedger(ledger_path)

    # 首次消费成功。
    assert ledger.consume("sealed_key") is True

    # 二次消费同一键 -> SealedViolation。
    with pytest.raises(SealedViolation):
        ledger.consume("sealed_key")

    # 同一文件上的全新实例可见此前的消费记录（文件持久化，跨实例可见）。
    fresh = SealedOnceLedger(ledger_path)
    assert fresh.was_consumed("sealed_key") is True


def test_kernel_gate_rejects_wrong_scope():
    gate = KernelGate(secret="test-secret")
    token = gate.issue(scope="holdout_eval", panel_fingerprint="fp-abc")

    # 正确 scope 通过。
    gate.require(token, "holdout_eval", "fp-abc")

    # 错误 scope -> CapabilityDenied。
    with pytest.raises(CapabilityDenied):
        gate.require(token, "sealed_eval", "fp-abc")


def test_hard_gate_has_no_threshold_param_and_returns_verdict():
    sig = inspect.signature(hard_gate)
    assert "threshold" not in sig.parameters

    verdict = hard_gate(sharpe=2.0, n_obs=200, n_trials=100, pvalues=[0.001, 0.02], rank_ic=0.05)
    assert isinstance(verdict, dict)
    assert "pass" in verdict
    assert isinstance(verdict["pass"], bool)
