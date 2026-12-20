"""What may stop a run, and nothing else: an optional step count, spend, token and wall-clock limit
for a turn and for a whole run, each set by the caller and each absent unless set. A run with no limit
goes on; the platform's spend cap at the billing layer bounds an account, not this harness. A command
that keeps failing earns the model a note, never an end.

Mirrors ``src/embedded/minimal/budget.rs``; ``spec/fixtures/steps.json`` is the contract.
"""

from __future__ import annotations

REPEAT_NUDGE_EVERY = 5


def exceeded(step: int, limit: int | None) -> bool:
    """Whether round ``step`` (1-based) is past ``limit``. No limit is never past."""
    return limit is not None and step > limit


def steps(limit: int, what: str) -> int:
    """An explicit step limit must allow at least one round; nothing bounds it from above."""
    if limit < 1:
        raise ValueError(f"{what} must be at least 1 step, got {limit} (leave it unset for no limit)")
    return limit


def tokens(limit: int, what: str) -> int:
    if limit < 1:
        raise ValueError(f"{what} must be at least 1 token, got {limit} (leave it unset for no limit)")
    return limit


def seconds(limit: int, what: str) -> int:
    if limit < 1:
        raise ValueError(f"{what} must be at least 1 second, got {limit} (leave it unset for no limit)")
    return limit


def usd(limit: float, what: str) -> float:
    """An explicit spend limit must be a positive, finite number of dollars."""
    if not (limit == limit and abs(limit) != float("inf")) or limit <= 0.0:
        raise ValueError(f"{what} must be a positive number of dollars, got {limit} (leave it unset for no limit)")
    return limit


def cost_exceeded(spent: float | None, cap: float | None) -> str | None:
    """The abort message when spend passed ``cap``; ``None`` while within it, with no cap, or when
    the route reports no cost (unknown spend is not zero spend, and cannot be compared)."""
    if spent is None or cap is None:
        return None
    return f"budget limit exceeded: cost ${spent:.4f} > max ${cap:.4f}" if spent > cap else None


def wall_exceeded(elapsed_secs: int, cap_secs: int | None) -> str | None:
    if cap_secs is None:
        return None
    return f"wall-clock limit exceeded: {elapsed_secs}s > max {cap_secs}s" if elapsed_secs > cap_secs else None


def tokens_exceeded(used: int, cap: int | None) -> str | None:
    """The abort message when a turn used more than ``cap`` tokens, input and output together."""
    if cap is None:
        return None
    return f"token limit exceeded: {used} > max {cap}" if used > cap else None


def default_run_caps() -> dict[str, float | int | None]:
    """A run has no limit unless it is given one."""
    return {"max_cost_usd": None, "max_tokens": None, "max_wall_secs": None}


def run_exceeded(spent_usd: float, tokens: int, elapsed_secs: int, caps: dict[str, float | int | None]) -> str | None:
    """The abort message when a whole run has gone past a limit: spend (known costs only), tokens,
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

    def nudge(self) -> str | None:
        """The note for the model once the same command has failed ``REPEAT_NUDGE_EVERY`` times in a row,
        and at every multiple of it. The run goes on."""
        if self.count > 0 and self.count % REPEAT_NUDGE_EVERY == 0:
            return f"the same command has now failed {self.count} times in a row; try a different approach"
        return None
