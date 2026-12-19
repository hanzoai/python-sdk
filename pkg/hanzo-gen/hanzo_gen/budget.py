"""Run budget: the ceiling on model/tool rounds, the nudge near it, the spend and wall-clock caps,
and the abort on a command that keeps failing.

Mirrors ``src/embedded/minimal/budget.rs``; ``spec/fixtures/steps.json`` is the contract.
"""

from __future__ import annotations

DEFAULT_MAX_STEPS = 100
HARD_MAX_STEPS = 1000
DEFAULT_MAX_COST_USD = 20.0
DEFAULT_MAX_WALL_SECS = 1800
DEFAULT_MAX_REPEAT_FAILURES = 5


def effective(configured: int) -> int:
    """The ceiling a turn runs under: ``configured`` held to ``1..=HARD_MAX_STEPS``."""
    return max(1, min(configured, HARD_MAX_STEPS))


def exceeded(step: int, ceiling: int) -> bool:
    """Whether round ``step`` (1-based) is past the ceiling."""
    return step > effective(ceiling)


def warning(step: int, ceiling: int) -> str | None:
    """The nudge when at most 20 rounds, and at most half the ceiling, remain."""
    ceiling = effective(ceiling)
    remaining = max(ceiling - step, 0)
    if ceiling > 1 and 0 < remaining <= 20 and remaining <= ceiling // 2:
        return f"{remaining} step(s) remaining before step ceiling ({ceiling}); wrap up and verify final output"
    return None


def check(configured: int, what: str) -> int:
    """Fail closed on an explicit ceiling outside ``1..=HARD_MAX_STEPS``."""
    if not 1 <= configured <= HARD_MAX_STEPS:
        raise ValueError(
            f"{what} must be between 1 and {HARD_MAX_STEPS} steps, got {configured} (default {DEFAULT_MAX_STEPS})"
        )
    return configured


def cost_exceeded(spent: float | None, cap: float | None) -> str | None:
    """The abort message when spend passed ``cap``; ``None`` while within it, with no cap, or when
    the route reports no cost (unknown spend is not zero spend, and is bounded by the other ceilings)."""
    if spent is None or cap is None:
        return None
    return f"budget ceiling exceeded: cost ${spent:.4f} > max ${cap:.4f}" if spent > cap else None


def wall_exceeded(elapsed_secs: int, cap_secs: int | None) -> str | None:
    if cap_secs is None:
        return None
    return f"wall-clock ceiling exceeded: {elapsed_secs}s > max {cap_secs}s" if elapsed_secs > cap_secs else None


class RepeatGuard:
    """Counts identical consecutive failing commands; a success or a different command resets it."""

    def __init__(self) -> None:
        self.last: str | None = None
        self.count = 0

    def observe(self, command: str, failed: bool) -> None:
        if not failed:
            self.last, self.count = None, 0
        elif self.last == command:
            self.count += 1
        else:
            self.last, self.count = command, 1

    def tripped(self, cap: int | None) -> str | None:
        if cap is None:
            return None
        return f"loop abort: the same command failed {self.count} times in a row" if self.count >= max(cap, 1) else None
