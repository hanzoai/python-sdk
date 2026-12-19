"""``RecursiveSI v1`` — Model-Agnostic Recursive Self-Improvement SDK.

Provides full Python parity with Hanzo's native Rust ``RecursiveSI v1`` schema & runner:
    - All 6 canonical tracks:
        ``RSI-Code``, ``RSI-Enterprise``, ``RSI-Science``,
        ``RSI-Agent``, ``RSI-Engine``, ``RSI-Transfer``
    - All 6 canonical ablation arms:
        ``A0_BASE``, ``A1_PROMPT_ONLY``, ``A2_SCAFFOLD_ONLY``,
        ``A3_WEIGHTS_ONLY``, ``A4_WEIGHTS_PLUS_SCAFFOLD``, ``A5_FULL_RECURSIVE``
    - Exact paired McNemar ``p``-value & Wilson 95% CI
    - Efficiency accounting: ``$/pp`` · ``kWh/pp`` · ``GPU-hr/pp``
    - Model-weight vs system-level gain attribution
    - Tamper-evident verifier sealing enforcing ``hanzo-vm`` or ``local-sandbox``
      and explicitly rejecting ``docker`` / ``runc`` / OCI container runtimes
"""

from __future__ import annotations

import hmac
import math
import hashlib
from enum import Enum
from typing import Any, Mapping, Callable, Sequence
from pathlib import Path
from datetime import datetime, timezone
from dataclasses import field, asdict, dataclass

from ._linalg import canonical_digest

__all__ = [
    "RECURSIVE_SI_SCHEMA_VERSION",
    "ALLOWED_SANDBOX_RUNTIMES",
    "FORBIDDEN_SANDBOX_RUNTIMES",
    "TrackId",
    "TrackSpec",
    "CANONICAL_TRACKS",
    "AblationArm",
    "AblationArmSpec",
    "ABLATION_ARMS",
    "ForbiddenSandboxError",
    "VerifierTamperError",
    "WilsonCI",
    "McNemarResult",
    "EfficiencyMetrics",
    "AttributionBreakdown",
    "VerifierSeal",
    "SealVerificationResult",
    "ArmEvaluation",
    "TrackReport",
    "RecursiveSIReport",
    "wilson_ci95",
    "paired_mcnemar",
    "compute_efficiency",
    "attribute_gain",
    "validate_sandbox_runtime",
    "seal_verifier",
    "verify_seal",
    "RecursiveSIRunner",
]

RECURSIVE_SI_SCHEMA_VERSION = "recursive-si-v1"

ALLOWED_SANDBOX_RUNTIMES: frozenset[str] = frozenset({"hanzo-vm", "local-sandbox"})
FORBIDDEN_SANDBOX_RUNTIMES: frozenset[str] = frozenset({"docker", "runc", "containerd", "podman", "crun", "kata"})


class ForbiddenSandboxError(ValueError):
    """Raised whenever a disallowed container runtime (e.g. docker, runc) is requested."""


class VerifierTamperError(RuntimeError):
    """Raised whenever a verifier seal check detects tampering or mismatch."""


# ---------------------------------------------------------------------------
# 1. All 6 Canonical RecursiveSI v1 Tracks
# ---------------------------------------------------------------------------


class TrackId(str, Enum):
    RSI_CODE = "RSI-Code"
    RSI_ENTERPRISE = "RSI-Enterprise"
    RSI_SCIENCE = "RSI-Science"
    RSI_AGENT = "RSI-Agent"
    RSI_ENGINE = "RSI-Engine"
    RSI_TRANSFER = "RSI-Transfer"


@dataclass(frozen=True)
class TrackSpec:
    track_id: TrackId
    title: str
    primary_metric: str
    verifier_mode: str
    description: str


CANONICAL_TRACKS: dict[TrackId, TrackSpec] = {
    TrackId.RSI_CODE: TrackSpec(
        track_id=TrackId.RSI_CODE,
        title="Code Synthesis & Self-Repair",
        primary_metric="pass@1",
        verifier_mode="deterministic_test_suite",
        description="Autonomous multi-file code patching, test synthesis, and deterministic verification.",
    ),
    TrackId.RSI_ENTERPRISE: TrackSpec(
        track_id=TrackId.RSI_ENTERPRISE,
        title="Enterprise Workflows & Structured Compliance",
        primary_metric="task_success_rate",
        verifier_mode="schema_and_policy_oracle",
        description="End-to-end enterprise tool use, policy compliance, and multi-system reconciliation.",
    ),
    TrackId.RSI_SCIENCE: TrackSpec(
        track_id=TrackId.RSI_SCIENCE,
        title="Scientific Hypothesis & Formal Verification",
        primary_metric="verified_discovery_rate",
        verifier_mode="formal_and_empirical_verifier",
        description="Hypothesis generation, numerical/symbolic proof checking, and reproducible experimentation.",
    ),
    TrackId.RSI_AGENT: TrackSpec(
        track_id=TrackId.RSI_AGENT,
        title="Long-Horizon Autonomous Agents",
        primary_metric="goal_completion_rate",
        verifier_mode="environment_state_oracle",
        description="Multi-step planning, error recovery, and tool orchestration under strict budgets.",
    ),
    TrackId.RSI_ENGINE: TrackSpec(
        track_id=TrackId.RSI_ENGINE,
        title="Systems, Kernel & Inference Optimization",
        primary_metric="correct_speedup_rate",
        verifier_mode="bit_exact_benchmark_oracle",
        description="Kernel optimization, memory layout, and inference throughput improvement with exactness gates.",
    ),
    TrackId.RSI_TRANSFER: TrackSpec(
        track_id=TrackId.RSI_TRANSFER,
        title="Zero-Shot Out-of-Domain Transfer",
        primary_metric="heldout_transfer_rate",
        verifier_mode="sealed_lockbox_oracle",
        description="Generalization of self-improvement gains to unseen held-out domains without regression.",
    ),
}


# ---------------------------------------------------------------------------
# 2. All 6 Canonical Ablation Arms
# ---------------------------------------------------------------------------


class AblationArm(str, Enum):
    A0_BASE = "base"
    A1_PROMPT_ONLY = "prompt_only"
    A2_SCAFFOLD_ONLY = "scaffold_only"
    A3_WEIGHTS_ONLY = "weights_only"
    A4_WEIGHTS_PLUS_SCAFFOLD = "weights_plus_scaffold"
    A5_FULL_RECURSIVE = "full_recursive"


@dataclass(frozen=True)
class AblationArmSpec:
    arm: AblationArm
    code: str
    modifies_weights: bool
    modifies_system: bool
    uses_recursive_loop: bool
    description: str


ABLATION_ARMS: dict[AblationArm, AblationArmSpec] = {
    AblationArm.A0_BASE: AblationArmSpec(
        arm=AblationArm.A0_BASE,
        code="A0",
        modifies_weights=False,
        modifies_system=False,
        uses_recursive_loop=False,
        description="Unmodified base model weights with fixed baseline harness.",
    ),
    AblationArm.A1_PROMPT_ONLY: AblationArmSpec(
        arm=AblationArm.A1_PROMPT_ONLY,
        code="A1",
        modifies_weights=False,
        modifies_system=True,
        uses_recursive_loop=False,
        description="Prompt/instruction optimization only; model weights strictly frozen.",
    ),
    AblationArm.A2_SCAFFOLD_ONLY: AblationArmSpec(
        arm=AblationArm.A2_SCAFFOLD_ONLY,
        code="A2",
        modifies_weights=False,
        modifies_system=True,
        uses_recursive_loop=False,
        description="System/agent/verifier scaffold improvements only; model weights strictly frozen.",
    ),
    AblationArm.A3_WEIGHTS_ONLY: AblationArmSpec(
        arm=AblationArm.A3_WEIGHTS_ONLY,
        code="A3",
        modifies_weights=True,
        modifies_system=False,
        uses_recursive_loop=False,
        description="Surgical weight-space updates only; baseline harness strictly frozen.",
    ),
    AblationArm.A4_WEIGHTS_PLUS_SCAFFOLD: AblationArmSpec(
        arm=AblationArm.A4_WEIGHTS_PLUS_SCAFFOLD,
        code="A4",
        modifies_weights=True,
        modifies_system=True,
        uses_recursive_loop=False,
        description="Combined surgical weight edits and system scaffold without recursive outer loop.",
    ),
    AblationArm.A5_FULL_RECURSIVE: AblationArmSpec(
        arm=AblationArm.A5_FULL_RECURSIVE,
        code="A5",
        modifies_weights=True,
        modifies_system=True,
        uses_recursive_loop=True,
        description="Full closed-loop RecursiveSI v1 cycle with sealed verifier and atomic rollback.",
    ),
}


# ---------------------------------------------------------------------------
# 3. Statistical & Efficiency Metrics
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WilsonCI:
    successes: int
    total: int
    rate: float
    lo: float
    hi: float
    half_width: float
    z: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def wilson_ci95(
    successes: int,
    total: int,
    *,
    z: float = 1.959963984540054,
) -> WilsonCI:
    """Exact Wilson score 95% confidence interval for a binomial proportion."""
    if total < 0:
        raise ValueError("total must be >= 0")
    if successes < 0 or successes > total:
        raise ValueError(f"successes ({successes}) must be in [0, {total}]")
    if total == 0:
        return WilsonCI(successes=0, total=0, rate=0.0, lo=0.0, hi=1.0, half_width=0.5, z=z)

    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    margin = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)) / denom
    lo = max(0.0, center - margin)
    hi = min(1.0, center + margin)
    return WilsonCI(
        successes=successes,
        total=total,
        rate=p,
        lo=lo,
        hi=hi,
        half_width=0.5 * (hi - lo),
        z=z,
    )


@dataclass(frozen=True)
class McNemarResult:
    n: int
    both_pass: int
    both_fail: int
    baseline_only: int  # b: baseline=1, candidate=0
    candidate_only: int  # c: baseline=0, candidate=1
    delta_rate: float
    delta_pp: float
    chi2_cc: float
    p_value: float
    significant_005: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _exact_binomial_two_sided_p(b: int, c: int) -> float:
    """Exact two-sided McNemar p-value via log-space binomial tail summation."""
    m = b + c
    if m == 0:
        return 1.0
    k = min(b, c)
    log_half = -m * math.log(2.0)
    log_fact_m = math.lgamma(m + 1)
    tail = 0.0
    for i in range(k + 1):
        log_term = log_fact_m - math.lgamma(i + 1) - math.lgamma(m - i + 1) + log_half
        tail += math.exp(log_term)
    return min(1.0, 2.0 * tail)


def paired_mcnemar(
    baseline_pass: Sequence[bool | int],
    candidate_pass: Sequence[bool | int],
    *,
    alpha: float = 0.05,
) -> McNemarResult:
    """Exact paired McNemar test on item-aligned binary pass/fail outcomes."""
    if len(baseline_pass) != len(candidate_pass):
        raise ValueError(f"Outcome length mismatch: {len(baseline_pass)} vs {len(candidate_pass)}")
    n = len(baseline_pass)
    if n == 0:
        raise ValueError("Outcomes must be non-empty")

    both_pass = both_fail = b = c = 0
    for base_ok, cand_ok in zip(baseline_pass, candidate_pass, strict=True):
        bo = bool(base_ok)
        co = bool(cand_ok)
        if bo and co:
            both_pass += 1
        elif not bo and not co:
            both_fail += 1
        elif bo and not co:
            b += 1
        else:
            c += 1

    m = b + c
    chi2_cc = ((max(abs(b - c) - 1.0, 0.0) ** 2) / m) if m > 0 else 0.0
    p_val = _exact_binomial_two_sided_p(b, c)
    delta_rate = (c - b) / n
    return McNemarResult(
        n=n,
        both_pass=both_pass,
        both_fail=both_fail,
        baseline_only=b,
        candidate_only=c,
        delta_rate=delta_rate,
        delta_pp=delta_rate * 100.0,
        chi2_cc=chi2_cc,
        p_value=p_val,
        significant_005=(p_val < alpha),
    )


@dataclass(frozen=True)
class EfficiencyMetrics:
    """Resource cost per percentage-point gain: ``$/pp`` · ``kWh/pp`` · ``GPU-hr/pp``."""

    gain_pp: float
    total_usd: float
    total_kwh: float
    total_gpu_hours: float
    usd_per_pp: float | None
    kwh_per_pp: float | None
    gpu_hr_per_pp: float | None
    is_positive_gain: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_efficiency(
    *,
    gain_pp: float,
    total_usd: float,
    total_kwh: float,
    total_gpu_hours: float,
) -> EfficiencyMetrics:
    """Compute ``$/pp``, ``kWh/pp``, and ``GPU-hr/pp`` cleanly (None when gain_pp <= 0)."""
    if total_usd < 0.0 or total_kwh < 0.0 or total_gpu_hours < 0.0:
        raise ValueError("Resource totals (USD, kWh, GPU-hours) must be non-negative")
    positive = gain_pp > 1e-12
    return EfficiencyMetrics(
        gain_pp=float(gain_pp),
        total_usd=float(total_usd),
        total_kwh=float(total_kwh),
        total_gpu_hours=float(total_gpu_hours),
        usd_per_pp=(total_usd / gain_pp) if positive else None,
        kwh_per_pp=(total_kwh / gain_pp) if positive else None,
        gpu_hr_per_pp=(total_gpu_hours / gain_pp) if positive else None,
        is_positive_gain=positive,
    )


# ---------------------------------------------------------------------------
# 4. Model-Weight vs System-Level Attribution
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AttributionBreakdown:
    """Decomposes RecursiveSI gain into weight-level, system-level, and synergy components."""

    base_rate: float
    weights_only_rate: float
    system_only_rate: float
    full_rate: float
    total_gain_pp: float
    weight_only_gain_pp: float
    system_only_gain_pp: float
    interaction_gain_pp: float
    weight_share: float
    system_share: float
    interaction_share: float
    attribution_label: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def attribute_gain(
    *,
    base_rate: float,
    weights_only_rate: float,
    system_only_rate: float,
    full_rate: float,
) -> AttributionBreakdown:
    """Attribute total improvement between model-weight edits and system-level scaffolding."""
    total_pp = (full_rate - base_rate) * 100.0
    weight_pp = (weights_only_rate - base_rate) * 100.0
    system_pp = (system_only_rate - base_rate) * 100.0
    interaction_pp = total_pp - weight_pp - system_pp

    if total_pp <= 1e-9:
        return AttributionBreakdown(
            base_rate=base_rate,
            weights_only_rate=weights_only_rate,
            system_only_rate=system_only_rate,
            full_rate=full_rate,
            total_gain_pp=total_pp,
            weight_only_gain_pp=weight_pp,
            system_only_gain_pp=system_pp,
            interaction_gain_pp=interaction_pp,
            weight_share=0.0,
            system_share=0.0,
            interaction_share=0.0,
            attribution_label="no_gain",
        )

    w_share = weight_pp / total_pp
    s_share = system_pp / total_pp
    i_share = interaction_pp / total_pp

    if i_share >= 0.25 and weight_pp > 0.0 and system_pp > 0.0:
        label = "synergistic"
    elif weight_pp >= system_pp and w_share >= 0.50:
        label = "weight_dominant"
    elif system_pp > weight_pp and s_share >= 0.50:
        label = "system_dominant"
    else:
        label = "mixed"

    return AttributionBreakdown(
        base_rate=base_rate,
        weights_only_rate=weights_only_rate,
        system_only_rate=system_only_rate,
        full_rate=full_rate,
        total_gain_pp=total_pp,
        weight_only_gain_pp=weight_pp,
        system_only_gain_pp=system_pp,
        interaction_gain_pp=interaction_pp,
        weight_share=w_share,
        system_share=s_share,
        interaction_share=i_share,
        attribution_label=label,
    )


# ---------------------------------------------------------------------------
# 5. Tamper-Evident Verifier Sealing (hanzo-vm / local-sandbox; NO docker/runc)
# ---------------------------------------------------------------------------


def validate_sandbox_runtime(sandbox_runtime: str) -> str:
    """Enforce native ``hanzo-vm`` or ``local-sandbox``; strictly reject ``docker``/``runc``."""
    rt = sandbox_runtime.strip().lower()
    if rt in FORBIDDEN_SANDBOX_RUNTIMES or any(bad in rt for bad in ("docker", "runc", "containerd", "podman")):
        raise ForbiddenSandboxError(
            f"Sandbox runtime {sandbox_runtime!r} is forbidden by RecursiveSI v1 policy; "
            f"use 'hanzo-vm' or 'local-sandbox' instead."
        )
    if rt not in ALLOWED_SANDBOX_RUNTIMES:
        raise ForbiddenSandboxError(
            f"Unsupported sandbox runtime {sandbox_runtime!r}; allowed: {sorted(ALLOWED_SANDBOX_RUNTIMES)}"
        )
    return rt


@dataclass(frozen=True)
class VerifierSeal:
    schema_version: str
    track_id: str
    sandbox_runtime: str
    verifier_code_sha256: str
    dataset_manifest_sha256: str
    sealed_at: str
    seal_digest: str
    hmac_signature: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SealVerificationResult:
    valid: bool
    reason: str
    expected_seal_digest: str
    actual_seal_digest: str


def _hash_verifier_source(verifier_source: bytes | str | Path) -> str:
    if isinstance(verifier_source, Path):
        data = verifier_source.read_bytes()
    elif isinstance(verifier_source, bytes):
        data = verifier_source
    else:
        data = verifier_source.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _compute_seal_digest(
    *,
    track_id: str,
    sandbox_runtime: str,
    verifier_code_sha256: str,
    dataset_manifest_sha256: str,
    sealed_at: str,
) -> str:
    return canonical_digest(
        {
            "schema_version": RECURSIVE_SI_SCHEMA_VERSION,
            "track_id": track_id,
            "sandbox_runtime": sandbox_runtime,
            "verifier_code_sha256": verifier_code_sha256,
            "dataset_manifest_sha256": dataset_manifest_sha256,
            "sealed_at": sealed_at,
        }
    )


def seal_verifier(
    track_id: TrackId | str,
    verifier_source: bytes | str | Path,
    dataset_manifest_sha256: str,
    *,
    sandbox_runtime: str = "hanzo-vm",
    signing_key: bytes | None = None,
    sealed_at: str | None = None,
) -> VerifierSeal:
    """Create a tamper-evident cryptographic seal over verifier code, dataset, and sandbox."""
    tid = track_id.value if isinstance(track_id, TrackId) else TrackId(track_id).value
    rt = validate_sandbox_runtime(sandbox_runtime)
    if not dataset_manifest_sha256 or len(dataset_manifest_sha256) < 16:
        raise ValueError("dataset_manifest_sha256 must be a valid hex digest")
    code_sha = _hash_verifier_source(verifier_source)
    ts = sealed_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    digest = _compute_seal_digest(
        track_id=tid,
        sandbox_runtime=rt,
        verifier_code_sha256=code_sha,
        dataset_manifest_sha256=dataset_manifest_sha256,
        sealed_at=ts,
    )
    sig = hmac.new(signing_key, digest.encode("ascii"), hashlib.sha256).hexdigest() if signing_key else None
    return VerifierSeal(
        schema_version=RECURSIVE_SI_SCHEMA_VERSION,
        track_id=tid,
        sandbox_runtime=rt,
        verifier_code_sha256=code_sha,
        dataset_manifest_sha256=dataset_manifest_sha256,
        sealed_at=ts,
        seal_digest=digest,
        hmac_signature=sig,
    )


def verify_seal(
    seal: VerifierSeal,
    current_verifier_source: bytes | str | Path,
    current_dataset_manifest_sha256: str,
    *,
    signing_key: bytes | None = None,
) -> SealVerificationResult:
    """Verify a ``VerifierSeal`` against live verifier bytes and dataset manifest digest."""
    validate_sandbox_runtime(seal.sandbox_runtime)
    current_code_sha = _hash_verifier_source(current_verifier_source)
    recomputed = _compute_seal_digest(
        track_id=seal.track_id,
        sandbox_runtime=seal.sandbox_runtime,
        verifier_code_sha256=current_code_sha,
        dataset_manifest_sha256=current_dataset_manifest_sha256,
        sealed_at=seal.sealed_at,
    )

    if current_code_sha != seal.verifier_code_sha256:
        return SealVerificationResult(False, "verifier_code_tampered", seal.seal_digest, recomputed)
    if current_dataset_manifest_sha256 != seal.dataset_manifest_sha256:
        return SealVerificationResult(False, "dataset_manifest_tampered", seal.seal_digest, recomputed)
    if not hmac.compare_digest(recomputed, seal.seal_digest):
        return SealVerificationResult(False, "seal_digest_mismatch", seal.seal_digest, recomputed)
    if signing_key is not None:
        expected_sig = hmac.new(signing_key, seal.seal_digest.encode("ascii"), hashlib.sha256).hexdigest()
        if not seal.hmac_signature or not hmac.compare_digest(seal.hmac_signature, expected_sig):
            return SealVerificationResult(False, "hmac_signature_invalid", seal.seal_digest, recomputed)
    return SealVerificationResult(True, "verified", seal.seal_digest, recomputed)


# ---------------------------------------------------------------------------
# 6. Model-Agnostic RecursiveSIRunner & Report
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ArmEvaluation:
    arm: str
    modifies_weights: bool
    modifies_system: bool
    outcomes: list[bool]
    wilson_ci95: WilsonCI
    mcnemar_vs_base: McNemarResult | None
    efficiency: EfficiencyMetrics
    total_usd: float
    total_kwh: float
    total_gpu_hours: float


@dataclass(frozen=True)
class TrackReport:
    track_id: str
    model_id: str
    seal: VerifierSeal
    arms: dict[str, ArmEvaluation]
    attribution: AttributionBreakdown | None


@dataclass(frozen=True)
class RecursiveSIReport:
    schema_version: str
    model_id: str
    sandbox_runtime: str
    tracks: list[TrackReport]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# Evaluator signature: (track_id, arm) -> (outcomes, usd, kwh, gpu_hours)
ArmEvaluator = Callable[[TrackId, AblationArm], tuple[Sequence[bool | int], float, float, float]]


class RecursiveSIRunner:
    """Model-agnostic runner for ``RecursiveSI v1`` tracks, ablation arms, and sealed verifiers."""

    def __init__(
        self,
        *,
        model_id: str,
        sandbox_runtime: str = "hanzo-vm",
        signing_key: bytes | None = None,
    ) -> None:
        self.model_id = model_id
        self.sandbox_runtime = validate_sandbox_runtime(sandbox_runtime)
        self._signing_key = signing_key

    def run_track(
        self,
        track_id: TrackId | str,
        *,
        verifier_source: bytes | str | Path,
        dataset_manifest_sha256: str,
        evaluator: ArmEvaluator,
        arms: Sequence[AblationArm] | None = None,
        seal: VerifierSeal | None = None,
    ) -> TrackReport:
        """Verify seal, execute requested ablation arms, and compute full statistical & attribution report."""
        tid = track_id if isinstance(track_id, TrackId) else TrackId(track_id)
        active_seal = seal or seal_verifier(
            tid,
            verifier_source,
            dataset_manifest_sha256,
            sandbox_runtime=self.sandbox_runtime,
            signing_key=self._signing_key,
        )
        check = verify_seal(
            active_seal,
            verifier_source,
            dataset_manifest_sha256,
            signing_key=self._signing_key,
        )
        if not check.valid:
            raise VerifierTamperError(f"Verifier seal rejected for {tid.value}: {check.reason}")

        arm_list = list(arms) if arms is not None else list(AblationArm)
        if AblationArm.A0_BASE not in arm_list:
            arm_list.insert(0, AblationArm.A0_BASE)

        raw_results: dict[AblationArm, tuple[list[bool], float, float, float]] = {}
        for arm in arm_list:
            outcomes_raw, usd, kwh, gpu_hr = evaluator(tid, arm)
            raw_results[arm] = ([bool(x) for x in outcomes_raw], float(usd), float(kwh), float(gpu_hr))

        base_outcomes = raw_results[AblationArm.A0_BASE][0]
        base_rate = sum(base_outcomes) / len(base_outcomes)

        arm_evals: dict[str, ArmEvaluation] = {}
        for arm in arm_list:
            spec = ABLATION_ARMS[arm]
            outcomes, usd, kwh, gpu_hr = raw_results[arm]
            ci = wilson_ci95(sum(outcomes), len(outcomes))
            mcnemar = None if arm == AblationArm.A0_BASE else paired_mcnemar(base_outcomes, outcomes)
            gain_pp = (ci.rate - base_rate) * 100.0
            eff = compute_efficiency(
                gain_pp=gain_pp,
                total_usd=usd,
                total_kwh=kwh,
                total_gpu_hours=gpu_hr,
            )
            arm_evals[arm.value] = ArmEvaluation(
                arm=arm.value,
                modifies_weights=spec.modifies_weights,
                modifies_system=spec.modifies_system,
                outcomes=outcomes,
                wilson_ci95=ci,
                mcnemar_vs_base=mcnemar,
                efficiency=eff,
                total_usd=usd,
                total_kwh=kwh,
                total_gpu_hours=gpu_hr,
            )

        attribution: AttributionBreakdown | None = None
        if (
            AblationArm.A3_WEIGHTS_ONLY.value in arm_evals
            and AblationArm.A2_SCAFFOLD_ONLY.value in arm_evals
            and (
                AblationArm.A5_FULL_RECURSIVE.value in arm_evals
                or AblationArm.A4_WEIGHTS_PLUS_SCAFFOLD.value in arm_evals
            )
        ):
            full_key = (
                AblationArm.A5_FULL_RECURSIVE.value
                if AblationArm.A5_FULL_RECURSIVE.value in arm_evals
                else AblationArm.A4_WEIGHTS_PLUS_SCAFFOLD.value
            )
            attribution = attribute_gain(
                base_rate=arm_evals[AblationArm.A0_BASE.value].wilson_ci95.rate,
                weights_only_rate=arm_evals[AblationArm.A3_WEIGHTS_ONLY.value].wilson_ci95.rate,
                system_only_rate=arm_evals[AblationArm.A2_SCAFFOLD_ONLY.value].wilson_ci95.rate,
                full_rate=arm_evals[full_key].wilson_ci95.rate,
            )

        return TrackReport(
            track_id=tid.value,
            model_id=self.model_id,
            seal=active_seal,
            arms=arm_evals,
            attribution=attribution,
        )

    def run_suite(
        self,
        *,
        tracks: Sequence[TrackId | str] | None = None,
        verifier_sources: Mapping[TrackId, bytes | str | Path],
        dataset_manifests: Mapping[TrackId, str],
        evaluator: ArmEvaluator,
        arms: Sequence[AblationArm] | None = None,
    ) -> RecursiveSIReport:
        """Execute a full multi-track RecursiveSI v1 evaluation suite."""
        track_list = [t if isinstance(t, TrackId) else TrackId(t) for t in (tracks or list(TrackId))]
        reports = [
            self.run_track(
                t,
                verifier_source=verifier_sources[t],
                dataset_manifest_sha256=dataset_manifests[t],
                evaluator=evaluator,
                arms=arms,
            )
            for t in track_list
        ]
        return RecursiveSIReport(
            schema_version=RECURSIVE_SI_SCHEMA_VERSION,
            model_id=self.model_id,
            sandbox_runtime=self.sandbox_runtime,
            tracks=reports,
        )
