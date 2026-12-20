# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""`hanzoai.learning` — RSI Alpha Continuous Learning Core namespace.

Re-exports the production `hanzo_learn` package (`pkg/hanzo-learn`) so callers
can import via either `from hanzoai.learning import ...` or `from hanzo_learn import ...`.
"""

from __future__ import annotations

import sys
from pathlib import Path

try:
    import hanzo_learn as _hl
except ImportError:  # pragma: no cover - editable monorepo fallback
    _pkg_dir = Path(__file__).resolve().parents[2] / "hanzo-learn"
    if _pkg_dir.is_dir() and str(_pkg_dir) not in sys.path:
        sys.path.insert(0, str(_pkg_dir))
    import hanzo_learn as _hl

from hanzo_learn import (
    MAGIC,
    CIPHER_AES_GCM,
    HAS_CRYPTOGRAPHY,
    CIPHER_STDLIB_ETM,
    DEFAULT_SAFETY_BOUNDARY,
    ActorKind,
    HMEMStore,
    MemoryEntry,
    MemoryScope,
    SkillRecord,
    FeatureFlags,
    MemoryStatus,
    HardwareProbe,
    LearningError,
    RetrievalItem,
    RollbackError,
    StepTelemetry,
    TenantContext,
    ExecutionProof,
    RecoveryAction,
    TaskDifficulty,
    CheckpointError,
    HardwareBackend,
    VersionSnapshot,
    RetrievalRequest,
    AcquisitionResult,
    IdleComputePolicy,
    RetrievalDecision,
    CheckpointKeyError,
    BudgetAuthorization,
    KaiGovernanceEngine,
    SafetyBoundaryGuard,
    CheckpointInspection,
    LifecycleSweepReport,
    TenantIsolationError,
    CheckpointTamperError,
    CheckpointTenantError,
    HardwareQualification,
    ProofVerificationError,
    SafetyBoundaryViolation,
    BudgetAuthorizationError,
    CloudLearningError,
    CloudLearningClient,
    compute_cloud_package_sha256,
    inspect_cloud_checkpoint_file,
    IdleComputeBudgetManager,
    AdaptiveRecoveryController,
    main,
    run_cli,
    __version__,
    build_parser,
    export_checkpoint,
    import_checkpoint,
    inspect_checkpoint,
)

__all__ = list(_hl.__all__)
