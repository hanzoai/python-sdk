# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""RSI Alpha Continuous Learning Core (`hanzo_learn` / `hanzoai.learning`)."""

from .cli import main, run_cli, build_parser
from .kai import AcquisitionResult, KaiGovernanceEngine, LifecycleSweepReport
from .store import HMEMStore
from .types import (
    ActorKind,
    MemoryEntry,
    MemoryScope,
    SkillRecord,
    FeatureFlags,
    MemoryStatus,
    RetrievalItem,
    StepTelemetry,
    TenantContext,
    ExecutionProof,
    RecoveryAction,
    TaskDifficulty,
    HardwareBackend,
    VersionSnapshot,
    RetrievalRequest,
    IdleComputePolicy,
    RetrievalDecision,
    HardwareQualification,
)
from .errors import (
    LearningError,
    RollbackError,
    CheckpointError,
    CheckpointKeyError,
    TenantIsolationError,
    CheckpointTamperError,
    CheckpointTenantError,
    ProofVerificationError,
    SafetyBoundaryViolation,
    BudgetAuthorizationError,
    CloudLearningError,
)
from .cloud_client import (
    CloudLearningClient,
    compute_cloud_package_sha256,
    inspect_cloud_checkpoint_file,
)
from .safety import DEFAULT_SAFETY_BOUNDARY, SafetyBoundaryGuard
from .hardware import HardwareProbe, BudgetAuthorization, IdleComputeBudgetManager
from .recovery import AdaptiveRecoveryController
from .checkpoint import (
    MAGIC,
    CIPHER_AES_GCM,
    HAS_CRYPTOGRAPHY,
    CIPHER_STDLIB_ETM,
    CheckpointInspection,
    export_checkpoint,
    import_checkpoint,
    inspect_checkpoint,
)

__version__ = "0.1.0"

__all__ = [
    "__version__",
    # Core store & safety
    "HMEMStore",
    "SafetyBoundaryGuard",
    "DEFAULT_SAFETY_BOUNDARY",
    # Kai governance
    "KaiGovernanceEngine",
    "AcquisitionResult",
    "LifecycleSweepReport",
    # Adaptive recovery
    "AdaptiveRecoveryController",
    "FeatureFlags",
    "StepTelemetry",
    "RecoveryAction",
    # Portable checkpoints
    "export_checkpoint",
    "inspect_checkpoint",
    "import_checkpoint",
    "CheckpointInspection",
    "CIPHER_AES_GCM",
    "CIPHER_STDLIB_ETM",
    "HAS_CRYPTOGRAPHY",
    "MAGIC",
    # Idle compute & hardware
    "HardwareProbe",
    "IdleComputeBudgetManager",
    "BudgetAuthorization",
    "HardwareBackend",
    "HardwareQualification",
    "IdleComputePolicy",
    # Domain types
    "ActorKind",
    "ExecutionProof",
    "MemoryEntry",
    "MemoryScope",
    "MemoryStatus",
    "RetrievalDecision",
    "RetrievalItem",
    "RetrievalRequest",
    "SkillRecord",
    "TaskDifficulty",
    "TenantContext",
    "VersionSnapshot",
    # Errors
    "LearningError",
    "TenantIsolationError",
    "SafetyBoundaryViolation",
    "ProofVerificationError",
    "CheckpointError",
    "CheckpointTamperError",
    "CheckpointKeyError",
    "CheckpointTenantError",
    "RollbackError",
    "BudgetAuthorizationError",
    "CloudLearningError",
    # Cloud /v1/learning client
    "CloudLearningClient",
    "compute_cloud_package_sha256",
    "inspect_cloud_checkpoint_file",
    # CLI
    "build_parser",
    "run_cli",
    "main",
]
