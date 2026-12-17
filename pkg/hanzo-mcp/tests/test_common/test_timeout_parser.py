"""Unit tests for timeout parsing and formatting."""

import pytest

from hanzo_mcp.tools.common.timeout_parser import format_timeout, parse_timeout


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0.0, "0s"),
        (0.01, "0.01s"),
        (0.001, "0.001s"),
        (0.000001, "0.000001s"),
        (0.5, "0.5s"),
        (0.999, "0.999s"),
        (1.0, "1s"),
        (1.5, "1.5s"),
        (30.0, "30s"),
        (60.0, "1m"),
        (90.0, "1.5m"),
        (3600.0, "1h"),
        (5400.0, "1.5h"),
    ],
)
def test_format_timeout(seconds: float, expected: str) -> None:
    assert format_timeout(seconds) == expected


@pytest.mark.parametrize("raw", ["0.01s", "0.001s", "0.000001s", "0.999s", "30s", "2m", "1.5h"])
def test_format_timeout_round_trips_through_parse_timeout(raw: str) -> None:
    parsed = parse_timeout(raw)
    formatted = format_timeout(parsed)
    assert parse_timeout(formatted) == pytest.approx(parsed)
