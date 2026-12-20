"""``spec/fixtures/gate.json`` through the Python mirror of the loop's gate."""

from __future__ import annotations

from hanzo_gen import gate, spec


def test_every_gate_fixture_decides_as_the_spec_says() -> None:
    cases = spec.fixture("gate")["cases"]
    assert len(cases) >= 16
    for c in cases:
        assert gate.decide(c["primary"], c["guards"]) == c["reasons"], c["name"]
    assert cases[0]["reasons"] == [], "the first case is the one that passes"
