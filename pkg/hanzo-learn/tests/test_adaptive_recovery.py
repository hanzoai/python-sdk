# Copyright 2026 Hanzo AI, Inc. All rights reserved.
"""Tests for Adaptive Recovery Controller (`FeatureFlags.rsi_alpha`, loop & premature-stop detection)."""

from __future__ import annotations

import pytest
from hanzo_learn import (
    FeatureFlags,
    StepTelemetry,
    TaskDifficulty,
    SafetyBoundaryGuard,
    AdaptiveRecoveryController,
)


def test_feature_flag_disabled_is_strict_noop() -> None:
    controller = AdaptiveRecoveryController(flags=FeatureFlags(rsi_alpha=False))
    steps = [
        StepTelemetry(step_index=1, action_signature="edit:foo.py", output_hash="h1"),
        StepTelemetry(step_index=2, action_signature="edit:foo.py", output_hash="h1"),
        StepTelemetry(step_index=3, action_signature="edit:foo.py", output_hash="h1"),
    ]
    action = controller.evaluate(steps, difficulty=TaskDifficulty.HARD)
    assert action.triggered is False
    assert action.feature_enabled is False
    assert action.mode == "standard"
    assert action.presence_penalty == 0.0
    assert action.budget_multiplier == 1.0


def test_feature_flag_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HANZO_RSI_ALPHA", "true")
    assert FeatureFlags.from_env().rsi_alpha is True
    monkeypatch.setenv("HANZO_RSI_ALPHA", "0")
    assert FeatureFlags.from_env().rsi_alpha is False


def test_difficulty_aware_loop_and_oscillation_detection() -> None:
    controller = AdaptiveRecoveryController(flags=FeatureFlags(rsi_alpha=True))

    # 2 identical steps: NOT enough for MEDIUM, IS enough for HARD
    two_repeats = [
        StepTelemetry(step_index=1, action_signature="pytest:fail", output_hash="a"),
        StepTelemetry(step_index=2, action_signature="pytest:fail", output_hash="b"),
    ]
    medium_action = controller.evaluate(two_repeats, difficulty=TaskDifficulty.MEDIUM)
    assert medium_action.triggered is False

    hard_action = controller.evaluate(
        two_repeats,
        difficulty=TaskDifficulty.HARD,
        base_token_budget=2000,
        base_step_budget=6,
    )
    assert hard_action.triggered is True
    assert hard_action.mode == "direct"
    assert hard_action.reason is not None and "action_repeat_loop" in hard_action.reason
    assert hard_action.presence_penalty > 0.0
    assert hard_action.budget_multiplier > 1.0
    assert hard_action.token_budget > 2000
    assert hard_action.step_budget > 6

    # A-B-A-B oscillation detection
    controller.reset()
    oscillation = [
        StepTelemetry(step_index=1, action_signature="patch_a", output_hash="h1"),
        StepTelemetry(step_index=2, action_signature="patch_b", output_hash="h2"),
        StepTelemetry(step_index=3, action_signature="patch_a", output_hash="h3"),
        StepTelemetry(step_index=4, action_signature="patch_b", output_hash="h4"),
    ]
    osc_action = controller.evaluate(oscillation, difficulty=TaskDifficulty.MEDIUM)
    assert osc_action.triggered is True
    assert osc_action.reason is not None and "oscillation_loop" in osc_action.reason
    assert osc_action.mode == "direct"


def test_premature_stop_detection_and_safety_boundary_clamping() -> None:
    strict_guard = SafetyBoundaryGuard(
        max_recovery_presence_penalty=0.5,
        max_recovery_budget_multiplier=2.0,
    )
    controller = AdaptiveRecoveryController(
        flags=FeatureFlags(rsi_alpha=True),
        safety_guard=strict_guard,
    )

    premature = [
        StepTelemetry(
            step_index=1,
            action_signature="plan",
            output_hash="h1",
            tokens_used=20,
            verification_passed=False,
            stopped_early=True,
            stop_reason="model_gave_up",
        )
    ]

    # Repeatedly trigger escalations; must NEVER exceed SafetyBoundaryGuard ceilings
    last_action = None
    for _ in range(6):
        last_action = controller.evaluate(
            premature,
            difficulty=TaskDifficulty.EXPERT,
            base_token_budget=1000,
            base_step_budget=5,
        )
        assert last_action.triggered is True
        assert last_action.mode == "direct"
        assert last_action.presence_penalty <= 0.5
        assert last_action.budget_multiplier <= 2.0
    assert last_action is not None
    assert last_action.token_budget == 2000
    assert last_action.step_budget == 10
