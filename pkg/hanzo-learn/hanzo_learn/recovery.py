# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""Adaptive Recovery Controller — feature-flagged (`FeatureFlags.rsi_alpha`) difficulty-aware
loop & premature-stop detection with bounded direct-mode switching, presence penalty, and
budget escalation.
"""

from __future__ import annotations

from collections.abc import Sequence

from .types import FeatureFlags, StepTelemetry, RecoveryAction, TaskDifficulty
from .safety import DEFAULT_SAFETY_BOUNDARY, SafetyBoundaryGuard

# Difficulty-calibrated detection thresholds:
# (identical_repeat_limit, stall_limit, min_tokens_before_stop)
_DIFFICULTY_THRESHOLDS: dict[TaskDifficulty, tuple[int, int, int]] = {
    TaskDifficulty.TRIVIAL: (3, 4, 0),
    TaskDifficulty.EASY: (3, 4, 16),
    TaskDifficulty.MEDIUM: (3, 3, 64),
    TaskDifficulty.HARD: (2, 3, 128),
    TaskDifficulty.EXPERT: (2, 2, 192),
}

# Progressive escalation ladders (clamped against SafetyBoundaryGuard).
_PENALTY_LADDER: tuple[float, ...] = (0.25, 0.45, 0.65, 0.80)
_MULTIPLIER_LADDER: tuple[float, ...] = (1.5, 2.0, 2.5, 3.0)


def _detect_loop(steps: Sequence[StepTelemetry], *, repeat_limit: int, stall_limit: int) -> str | None:
    """Detect exact repetition loops, A-B-A-B oscillations, or zero-progress output stalls."""
    if len(steps) < 2:
        return None

    # 1. Exact consecutive action repetition
    if len(steps) >= repeat_limit:
        tail = steps[-repeat_limit:]
        if len({s.action_signature for s in tail}) == 1:
            return f"action_repeat_loop:{tail[-1].action_signature}"

    # 2. A-B-A-B alternating oscillation
    if len(steps) >= 4:
        a1, b1, a2, b2 = (s.action_signature for s in steps[-4:])
        if a1 == a2 and b1 == b2 and a1 != b1:
            return f"oscillation_loop:{a1}<->{b1}"

    # 3. Zero-progress output stall (identical output hash across consecutive steps)
    if len(steps) >= stall_limit:
        tail = steps[-stall_limit:]
        if len({s.output_hash for s in tail}) == 1:
            return f"output_stall:{tail[-1].output_hash[:12]}"

    return None


def _detect_premature_stop(
    steps: Sequence[StepTelemetry],
    *,
    difficulty: TaskDifficulty,
    min_tokens_before_stop: int,
    require_verification: bool,
) -> str | None:
    """Detect premature stop before verification passes or with under-invested output."""
    if not steps:
        return None
    last = steps[-1]
    if not last.stopped_early:
        return None
    if last.verification_passed:
        return None

    if require_verification and difficulty is not TaskDifficulty.TRIVIAL:
        return f"premature_stop_unverified:{last.stop_reason or 'stopped_without_verification'}"

    total_tokens = sum(max(0, s.tokens_used) for s in steps)
    if total_tokens < min_tokens_before_stop:
        return f"premature_stop_underbudget:{total_tokens}<{min_tokens_before_stop}"
    return None


class AdaptiveRecoveryController:
    """Difficulty-aware loop & premature-stop recovery controller gated by `FeatureFlags.rsi_alpha`."""

    def __init__(
        self,
        *,
        flags: FeatureFlags | None = None,
        safety_guard: SafetyBoundaryGuard = DEFAULT_SAFETY_BOUNDARY,
    ) -> None:
        self._flags = flags if flags is not None else FeatureFlags.from_env()
        self._guard = safety_guard
        self._guard.verify_integrity()
        self._escalation_level = 0

    @property
    def flags(self) -> FeatureFlags:
        return self._flags

    @property
    def escalation_level(self) -> int:
        return self._escalation_level

    def reset(self) -> None:
        self._escalation_level = 0

    def evaluate(
        self,
        steps: Sequence[StepTelemetry],
        *,
        difficulty: TaskDifficulty = TaskDifficulty.MEDIUM,
        base_token_budget: int = 2048,
        base_step_budget: int = 8,
        require_verification: bool = True,
    ) -> RecoveryAction:
        """Inspect execution telemetry and decide whether to switch strategy.

        When `FeatureFlags.rsi_alpha` is False, always returns a passive no-op directive.
        """
        self._guard.verify_integrity()
        if not self._flags.rsi_alpha:
            return RecoveryAction(
                triggered=False,
                reason=None,
                mode="standard",
                presence_penalty=0.0,
                budget_multiplier=1.0,
                token_budget=base_token_budget,
                step_budget=base_step_budget,
                escalation_level=0,
                feature_enabled=False,
            )

        repeat_limit, stall_limit, min_tokens = _DIFFICULTY_THRESHOLDS[difficulty]

        reason = _detect_loop(steps, repeat_limit=repeat_limit, stall_limit=stall_limit)
        if reason is None:
            reason = _detect_premature_stop(
                steps,
                difficulty=difficulty,
                min_tokens_before_stop=min_tokens,
                require_verification=require_verification,
            )

        if reason is None:
            return RecoveryAction(
                triggered=False,
                reason=None,
                mode="standard",
                presence_penalty=0.0,
                budget_multiplier=1.0,
                token_budget=base_token_budget,
                step_budget=base_step_budget,
                escalation_level=self._escalation_level,
                feature_enabled=True,
            )

        # Escalate strategy: direct execution mode + presence penalty + budget escalation
        self._escalation_level = min(self._escalation_level + 1, len(_PENALTY_LADDER))
        idx = self._escalation_level - 1

        # Harder tasks step up faster on initial trigger
        if difficulty in {TaskDifficulty.HARD, TaskDifficulty.EXPERT} and idx == 0:
            raw_penalty = _PENALTY_LADDER[1]
            raw_multiplier = _MULTIPLIER_LADDER[1]
        else:
            raw_penalty = _PENALTY_LADDER[idx]
            raw_multiplier = _MULTIPLIER_LADDER[idx]

        penalty, multiplier = self._guard.clamp_recovery_parameters(
            presence_penalty=raw_penalty,
            budget_multiplier=raw_multiplier,
        )
        return RecoveryAction(
            triggered=True,
            reason=reason,
            mode="direct",
            presence_penalty=penalty,
            budget_multiplier=multiplier,
            token_budget=int(round(base_token_budget * multiplier)),
            step_budget=int(round(base_step_budget * multiplier)),
            escalation_level=self._escalation_level,
            feature_enabled=True,
        )
