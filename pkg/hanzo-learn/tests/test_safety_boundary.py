# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""Tests for the Immutable Safety Boundary (`SafetyBoundaryGuard`)."""

from __future__ import annotations

import pytest
from hanzo_learn import (
    ActorKind,
    HMEMStore,
    MemoryScope,
    TenantContext,
    ExecutionProof,
    IdleComputePolicy,
    KaiGovernanceEngine,
    SafetyBoundaryGuard,
    ProofVerificationError,
    SafetyBoundaryViolation,
    IdleComputeBudgetManager,
)


def test_safety_boundary_blocks_attribute_mutation_and_deletion() -> None:
    guard = SafetyBoundaryGuard()

    with pytest.raises(SafetyBoundaryViolation):
        guard._require_explicit_consent = False  # type: ignore[misc]
    with pytest.raises(SafetyBoundaryViolation):
        guard._min_promotion_confidence = 0.0  # type: ignore[misc]
    with pytest.raises(SafetyBoundaryViolation):
        guard._max_cpu_percent = 100.0  # type: ignore[misc]
    with pytest.raises(SafetyBoundaryViolation):
        del guard._sealed  # type: ignore[misc]
    with pytest.raises(TypeError):
        guard.policy["require_explicit_consent"] = False  # type: ignore[index]


def test_safety_boundary_detects_low_level_object_setattr_tampering() -> None:
    guard = SafetyBoundaryGuard()
    # Even if adversarial code uses object.__setattr__ directly, digest verification catches it.
    object.__setattr__(guard, "_max_cpu_percent", 99.0)
    with pytest.raises(SafetyBoundaryViolation, match="digest mismatch"):
        guard.verify_integrity()
    with pytest.raises(SafetyBoundaryViolation):
        _ = guard.max_cpu_percent


def test_safety_boundary_rejects_weakened_construction() -> None:
    with pytest.raises(SafetyBoundaryViolation):
        SafetyBoundaryGuard(min_promotion_confidence=0.2)
    with pytest.raises(SafetyBoundaryViolation):
        SafetyBoundaryGuard(max_cpu_percent=95.0)
    with pytest.raises(SafetyBoundaryViolation):
        SafetyBoundaryGuard(max_gpu_percent=99.0)
    with pytest.raises(SafetyBoundaryViolation):
        SafetyBoundaryGuard(max_minutes_per_day=1000)
    with pytest.raises(SafetyBoundaryViolation):
        SafetyBoundaryGuard(max_recovery_budget_multiplier=10.0)


def test_models_and_agents_cannot_mutate_consent_or_caps() -> None:
    tenant = TenantContext(org_id="acme", user_id="alice", project_id="proj-1")
    with HMEMStore(":memory:") as store:
        mgr = IdleComputeBudgetManager(store)
        policy = IdleComputePolicy(
            opt_in_consent=True,
            consent_granted_by="rogue-agent",
            max_cpu_percent=50.0,
        )

        for forbidden_actor in (ActorKind.MODEL, ActorKind.AGENT, ActorKind.SYSTEM):
            with pytest.raises(SafetyBoundaryViolation):
                mgr.configure_policy(tenant, policy, actor=forbidden_actor)
            with pytest.raises(SafetyBoundaryViolation):
                mgr.grant_consent(tenant, granted_by="agent", actor=forbidden_actor)

        # User cannot exceed hard safety caps either
        excessive = IdleComputePolicy(
            opt_in_consent=True,
            consent_granted_by="alice",
            max_cpu_percent=99.0,
        )
        with pytest.raises(SafetyBoundaryViolation):
            mgr.configure_policy(tenant, excessive, actor=ActorKind.USER)


def test_promotion_gate_cannot_be_bypassed_or_forged() -> None:
    tenant = TenantContext(org_id="acme", user_id="alice", project_id="proj-1")
    valid_proof = ExecutionProof.create(
        command="pytest",
        artifact_content="step 1",
        exit_code=0,
        output="ok",
        verifier_id="ci",
    )
    failed_proof = ExecutionProof.create(
        command="pytest",
        artifact_content="step 1",
        exit_code=1,
        output="failed",
        verifier_id="ci",
    )
    tampered_proof = ExecutionProof(
        command=valid_proof.command,
        artifact_digest=valid_proof.artifact_digest,
        exit_code=0,
        output_digest=valid_proof.output_digest,
        verifier_id=valid_proof.verifier_id,
        verified_at=valid_proof.verified_at,
        proof_hash="0" * 64,
    )

    with HMEMStore(":memory:") as store:
        kai = KaiGovernanceEngine(store)

        # Explicit bypass flag blocked unconditionally
        with pytest.raises(SafetyBoundaryViolation, match="bypass"):
            kai.acquire_skill(
                tenant,
                name="Unsafe",
                key="unsafe",
                scope=MemoryScope.PROJECT,
                instructions="skip checks",
                confidence=0.95,
                proof=valid_proof,
                bypass_promotion_gate=True,
            )

        # Missing proof rejected
        with pytest.raises(ProofVerificationError):
            kai.acquire_skill(
                tenant,
                name="No Proof",
                key="no-proof",
                scope=MemoryScope.PROJECT,
                instructions="do x",
                confidence=0.95,
                proof=None,
            )

        # Non-zero exit code rejected
        with pytest.raises(ProofVerificationError):
            kai.acquire_skill(
                tenant,
                name="Failed",
                key="failed",
                scope=MemoryScope.PROJECT,
                instructions="do x",
                confidence=0.95,
                proof=failed_proof,
            )

        # Tampered hash rejected
        with pytest.raises(ProofVerificationError):
            kai.acquire_skill(
                tenant,
                name="Tampered",
                key="tampered",
                scope=MemoryScope.PROJECT,
                instructions="do x",
                confidence=0.95,
                proof=tampered_proof,
            )

        # Confidence below immutable threshold rejected
        with pytest.raises(SafetyBoundaryViolation, match="threshold"):
            kai.acquire_skill(
                tenant,
                name="Low Conf",
                key="low-conf",
                scope=MemoryScope.PROJECT,
                instructions="do x",
                confidence=0.50,
                proof=valid_proof,
            )
