# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""Exception hierarchy for the RSI Alpha Continuous Learning Core."""

from __future__ import annotations


class LearningError(Exception):
    """Base error for all RSI Alpha continuous learning operations."""


class TenantIsolationError(LearningError):
    """Raised when a read, write, export, import, reset, or rollback crosses tenant boundaries."""


class SafetyBoundaryViolation(LearningError):
    """Raised when code, a model, or an agent attempts to violate or mutate the safety boundary."""


class ProofVerificationError(LearningError):
    """Raised when an execution proof is missing, invalid, failed, or hash-mismatched."""


class CheckpointError(LearningError):
    """Base error for `.hmempkg` checkpoint packaging and loading."""


class CheckpointTamperError(CheckpointError):
    """Raised when ciphertext, AAD header, or content SHA-256 integrity checks fail."""


class CheckpointKeyError(CheckpointError):
    """Raised when the provided passphrase/key fails key-commitment verification."""


class CheckpointTenantError(CheckpointError, TenantIsolationError):
    """Raised when a `.hmempkg` archive belongs to a different tenant than the target context."""


class RollbackError(LearningError):
    """Raised when a rollback target version is missing, corrupted, or invalid."""


class BudgetAuthorizationError(LearningError):
    """Raised when idle-compute execution is requested without consent or above configured caps."""


class CloudLearningError(LearningError):
    """Raised when a remote `/v1/learning` HTTP request fails."""

    def __init__(self, message: str, *, status_code: int = 0, body: object = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.body = body
