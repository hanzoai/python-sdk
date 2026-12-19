"""Unit tests for ``RecursiveSI v1`` SDK: 6 canonical tracks, 6 ablation arms, paired McNemar,
Wilson 95% CI, $/pp · kWh/pp · GPU-hr/pp, weight-vs-system attribution, and tamper-evident
verifier sealing (hanzo-vm / local-sandbox only; docker/runc forbidden)."""

from __future__ import annotations

import math

import pytest
from hanzo_wsp.recursive_si import (
    ABLATION_ARMS,
    CANONICAL_TRACKS,
    RECURSIVE_SI_SCHEMA_VERSION,
    TrackId,
    AblationArm,
    RecursiveSIRunner,
    VerifierTamperError,
    ForbiddenSandboxError,
    verify_seal,
    wilson_ci95,
    seal_verifier,
    attribute_gain,
    paired_mcnemar,
    compute_efficiency,
    validate_sandbox_runtime,
)


def test_canonical_tracks_and_ablation_arms():
    assert len(CANONICAL_TRACKS) == 6
    assert {t.value for t in CANONICAL_TRACKS} == {
        "RSI-Code",
        "RSI-Enterprise",
        "RSI-Science",
        "RSI-Agent",
        "RSI-Engine",
        "RSI-Transfer",
    }

    assert len(ABLATION_ARMS) == 6
    assert ABLATION_ARMS[AblationArm.A0_BASE].modifies_weights is False
    assert ABLATION_ARMS[AblationArm.A0_BASE].modifies_system is False
    assert ABLATION_ARMS[AblationArm.A2_SCAFFOLD_ONLY].modifies_weights is False
    assert ABLATION_ARMS[AblationArm.A2_SCAFFOLD_ONLY].modifies_system is True
    assert ABLATION_ARMS[AblationArm.A3_WEIGHTS_ONLY].modifies_weights is True
    assert ABLATION_ARMS[AblationArm.A3_WEIGHTS_ONLY].modifies_system is False
    assert ABLATION_ARMS[AblationArm.A5_FULL_RECURSIVE].uses_recursive_loop is True


def test_wilson_ci95():
    ci = wilson_ci95(50, 100)
    assert math.isclose(ci.rate, 0.5, abs_tol=1e-12)
    assert 0.40 < ci.lo < 0.41
    assert 0.59 < ci.hi < 0.60

    ci_zero = wilson_ci95(0, 20)
    assert ci_zero.lo == 0.0
    assert 0.0 < ci_zero.hi < 0.20

    ci_full = wilson_ci95(20, 20)
    assert ci_full.hi == 1.0
    assert 0.80 < ci_full.lo < 1.0

    ci_empty = wilson_ci95(0, 0)
    assert ci_empty.lo == 0.0 and ci_empty.hi == 1.0


def test_paired_mcnemar():
    # Equal discordant pairs -> p = 1.0
    base = [1, 1, 0, 0, 1, 0]
    cand = [1, 0, 1, 0, 1, 0]
    eq = paired_mcnemar(base, cand)
    assert eq.baseline_only == 1 and eq.candidate_only == 1
    assert math.isclose(eq.p_value, 1.0, abs_tol=1e-12)
    assert eq.significant_005 is False

    # Strong asymmetric gain: b=1, c=15 -> exact two-sided p = 2 * (1 + 16) / 2^16 = 34/65536
    base2 = [1] * 20 + [0] * 20
    cand2 = [1] * 19 + [0] + [1] * 15 + [0] * 5
    res = paired_mcnemar(base2, cand2)
    assert res.baseline_only == 1
    assert res.candidate_only == 15
    assert math.isclose(res.p_value, 34.0 / 65536.0, rel_tol=1e-9)
    assert res.significant_005 is True
    assert math.isclose(res.delta_pp, 35.0, abs_tol=1e-9)


def test_efficiency_and_attribution():
    eff = compute_efficiency(gain_pp=10.0, total_usd=25.0, total_kwh=4.0, total_gpu_hours=2.5)
    assert eff.is_positive_gain is True
    assert math.isclose(eff.usd_per_pp or 0.0, 2.5, abs_tol=1e-12)
    assert math.isclose(eff.kwh_per_pp or 0.0, 0.4, abs_tol=1e-12)
    assert math.isclose(eff.gpu_hr_per_pp or 0.0, 0.25, abs_tol=1e-12)

    neg = compute_efficiency(gain_pp=-2.0, total_usd=10.0, total_kwh=1.0, total_gpu_hours=0.5)
    assert neg.is_positive_gain is False
    assert neg.usd_per_pp is None and neg.kwh_per_pp is None and neg.gpu_hr_per_pp is None

    # Weight-dominant attribution
    attr_w = attribute_gain(base_rate=0.50, weights_only_rate=0.68, system_only_rate=0.54, full_rate=0.72)
    assert attr_w.attribution_label == "weight_dominant"
    assert math.isclose(attr_w.weight_only_gain_pp, 18.0, abs_tol=1e-9)
    assert math.isclose(attr_w.system_only_gain_pp, 4.0, abs_tol=1e-9)
    assert math.isclose(attr_w.interaction_gain_pp, 0.0, abs_tol=1e-9)

    # Synergistic attribution
    attr_s = attribute_gain(base_rate=0.50, weights_only_rate=0.55, system_only_rate=0.55, full_rate=0.70)
    assert attr_s.attribution_label == "synergistic"
    assert math.isclose(attr_s.interaction_gain_pp, 10.0, abs_tol=1e-9)


def test_verifier_sealing_and_forbidden_sandboxes():
    assert validate_sandbox_runtime("hanzo-vm") == "hanzo-vm"
    assert validate_sandbox_runtime("local-sandbox") == "local-sandbox"

    for bad in ("docker", "runc", "containerd", "podman", "crun", "docker-compose"):
        with pytest.raises(ForbiddenSandboxError):
            validate_sandbox_runtime(bad)

    manifest = "a" * 64
    key = b"test-hmac-secret"
    verifier_code = b"def verify(pred, gold): return pred.strip() == gold.strip()\n"
    seal = seal_verifier(
        TrackId.RSI_CODE,
        verifier_code,
        manifest,
        sandbox_runtime="hanzo-vm",
        signing_key=key,
    )
    ok = verify_seal(seal, verifier_code, manifest, signing_key=key)
    assert ok.valid is True

    # Single-byte code tamper detected
    tampered = verify_seal(seal, verifier_code + b" ", manifest, signing_key=key)
    assert tampered.valid is False
    assert tampered.reason == "verifier_code_tampered"

    # Dataset manifest tamper detected
    bad_manifest = verify_seal(seal, verifier_code, "b" * 64, signing_key=key)
    assert bad_manifest.valid is False
    assert bad_manifest.reason == "dataset_manifest_tampered"

    # Invalid HMAC key detected
    bad_key = verify_seal(seal, verifier_code, manifest, signing_key=b"wrong-key")
    assert bad_key.valid is False
    assert bad_key.reason == "hmac_signature_invalid"


def test_recursive_si_runner_full_6_tracks_and_6_arms():
    runner = RecursiveSIRunner(model_id="generic-model-7b", sandbox_runtime="hanzo-vm", signing_key=b"seal-k")

    def evaluator(track: TrackId, arm: AblationArm) -> tuple[list[bool], float, float, float]:
        # Deterministic 40-item binary outcomes showing progressive improvement across arms
        pass_counts = {
            AblationArm.A0_BASE: 20,
            AblationArm.A1_PROMPT_ONLY: 22,
            AblationArm.A2_SCAFFOLD_ONLY: 24,
            AblationArm.A3_WEIGHTS_ONLY: 29,
            AblationArm.A4_WEIGHTS_PLUS_SCAFFOLD: 33,
            AblationArm.A5_FULL_RECURSIVE: 36,
        }
        k = pass_counts[arm]
        outcomes = [True] * k + [False] * (40 - k)
        return outcomes, 12.0, 2.0, 1.0

    verifiers = {t: f"verifier-for-{t.value}".encode() for t in TrackId}
    manifests = {t: f"{idx:064x}" for idx, t in enumerate(TrackId, start=1)}

    report = runner.run_suite(
        verifier_sources=verifiers,
        dataset_manifests=manifests,
        evaluator=evaluator,
    )
    assert report.schema_version == RECURSIVE_SI_SCHEMA_VERSION
    assert len(report.tracks) == 6
    for tr in report.tracks:
        assert len(tr.arms) == 6
        full = tr.arms[AblationArm.A5_FULL_RECURSIVE.value]
        assert full.mcnemar_vs_base is not None
        assert full.mcnemar_vs_base.significant_005 is True
        assert full.efficiency.usd_per_pp is not None
        assert full.efficiency.kwh_per_pp is not None
        assert full.efficiency.gpu_hr_per_pp is not None
        assert tr.attribution is not None
        assert tr.attribution.weight_only_gain_pp > tr.attribution.system_only_gain_pp

    # Tampered pre-built seal MUST abort execution
    bad_seal = seal_verifier(TrackId.RSI_SCIENCE, b"original", manifests[TrackId.RSI_SCIENCE], signing_key=b"seal-k")
    with pytest.raises(VerifierTamperError):
        runner.run_track(
            TrackId.RSI_SCIENCE,
            verifier_source=b"tampered!",
            dataset_manifest_sha256=manifests[TrackId.RSI_SCIENCE],
            evaluator=evaluator,
            seal=bad_seal,
        )
