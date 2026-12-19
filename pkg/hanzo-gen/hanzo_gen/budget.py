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
DEFAULT_MAX_TOKENS = 2_000_000
HARD_MAX_WALL_SECS = 86_400
HARD_MAX_COST_USD = 1_000.0
HARD_MAX_TOKENS = 100_000_000
HARD_RUN_MAX_COST_USD = 10_000.0
HARD_RUN_MAX_TOKENS = 2_000_000_000
DEFAULT_RUN_MAX_COST_USD = 200.0
DEFAULT_RUN_MAX_TOKENS = 50_000_000
DEFAULT_RUN_MAX_WALL_SECS = 6 * 3600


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


def tokens_exceeded(used: int, cap: int | None) -> str | None:
    """The abort message when a turn used more than ``cap`` tokens, input and output together; the
    bound on a route that reports no cost, where the spend cap can never trip."""
    if cap is None:
        return None
    return f"token ceiling exceeded: {used} > max {cap}" if used > cap else None


def check_wall(secs: int, what: str) -> int:
    """Fail closed on a wall-clock override outside ``1..=HARD_MAX_WALL_SECS``."""
    if not 1 <= secs <= HARD_MAX_WALL_SECS:
        raise ValueError(f"{what} must be between 1 and {HARD_MAX_WALL_SECS} seconds, got {secs} (default {DEFAULT_MAX_WALL_SECS})")
    return secs


def check_usd(usd: float, ceiling: float, what: str) -> float:
    """Fail closed on a spend ceiling that is not a positive, finite number of dollars, or is past ``ceiling``."""
    if not (usd == usd and abs(usd) != float("inf")) or usd <= 0.0 or usd > ceiling:
        raise ValueError(f"{what} must be a positive number of dollars, at most {ceiling}, got {usd}")
    return usd


def check_tokens(tokens: int, ceiling: int, what: str) -> int:
    """Fail closed on a token ceiling outside ``1..=ceiling``."""
    if not 1 <= tokens <= ceiling:
        raise ValueError(f"{what} must be between 1 and {ceiling} tokens, got {tokens}")
    return tokens


def default_run_caps() -> dict[str, float | int | None]:
    return {"max_cost_usd": DEFAULT_RUN_MAX_COST_USD, "max_tokens": DEFAULT_RUN_MAX_TOKENS, "max_wall_secs": DEFAULT_RUN_MAX_WALL_SECS}


def run_exceeded(spent_usd: float, tokens: int, elapsed_secs: int, caps: dict[str, float | int | None]) -> str | None:
    """The abort message when a whole run has gone past a ceiling: spend (known costs only), tokens,
    or wall clock, in that order."""
    message = (
        cost_exceeded(spent_usd, caps.get("max_cost_usd"))
        or tokens_exceeded(tokens, caps.get("max_tokens"))
        or wall_exceeded(elapsed_secs, caps.get("max_wall_secs"))
    )
    return f"run {message}" if message else None


def normalise_command(command: str) -> str:
    """A command with its whitespace collapsed, a trailing ``;`` or ``&`` and a trailing ``# comment``
    dropped: what two attempts at the same thing have in common when only the spelling changed."""
    text = command.strip()
    i = text.find(" #")
    if i >= 0:
        text = text[:i].rstrip()
    text = text.rstrip(";&").rstrip()
    return " ".join(text.split())


class RepeatGuard:
    """Counts identical consecutive failing commands, compared as ``normalise_command`` spells them;
    a success or a different command resets it."""

    def __init__(self) -> None:
        self.last: str | None = None
        self.count = 0

    def observe(self, command: str, failed: bool) -> None:
        command = normalise_command(command)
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
