"""`Arena` against the fake: catalog, board, claims it reads, presets, and a run request that spends nothing."""

from __future__ import annotations

from conftest import HANZO
from hanzo_research import Arena, Research
from hanzo_research.benchmark import Preset


def arena(server, token=HANZO, org=None):
    return Arena(base=server.url, api_key=token, org=org)


def held(server, org="hanzo", visibility="private", **kw):
    """A claim the server already holds: its own row, since no client files one."""
    server.fake.claims.append(
        {
            "benchmark": "gpqa_diamond",
            "provider": "hanzo",
            "model": "enso-ultra",
            "score": 91.4,
            "protocol": "hanzo-measured",
            "source": "https://api.hanzo.ai/v1/research/runs?org=hanzo&id=r",
            "org": org,
            "visibility": visibility,
            "origin": "stored",
            "at": "2026-10-15T00:00:00Z",
            "by": "u-1",
            **kw,
        }
    )


def test_reads(server):
    a = arena(server)
    assert [e.id for e in a.catalog()] == ["gpqa_diamond", "livecodebench"] and a.catalog()[0].items == 198
    assert a.compare("x", "y").mcnemar_p == 1.0
    assert a.history("gpqa_diamond", model="x") == []
    assert a.presets()[0].panel == 3
    assert server.fake.requests[-3]["query"] == {"benchmark": "gpqa_diamond", "a": "x", "b": "y"}


def test_the_board_reads_the_claims_the_server_holds(server):
    a = arena(server)
    held(server, visibility="public")
    held(server, org="admin", visibility="public", model="zen5")
    held(server, model="secret")
    assert [c.org for c in a.claims(benchmark="gpqa_diamond")] == ["hanzo", "admin", "hanzo"]
    rows = a.leaderboard("gpqa_diamond").rows
    assert [r.model for r in rows] == ["zen5"] and rows[0].published == 91.4 and rows[0].measured is None
    assert "secret" in {c.model for c in a.claims()}
    assert "secret" not in {c.model for c in Arena(base=server.url, api_key="").claims()}


def test_a_client_files_no_claim(server):
    assert not hasattr(Arena, "post_claims") and not hasattr(Research(base=server.url, api_key=HANZO, repo=".").arena, "post_claims")
    a = arena(server)
    a.claims()
    a.leaderboard()
    assert {q["method"] for q in server.fake.requests} == {"GET"}


def test_a_run_request_answers_what_is_held(server):
    server.fake.attempt_rows += [
        {"benchmark": "gpqa_diamond", "model": "zen5-pro", "run": "r1", "correct": c} for c in (True, True, False, True)
    ]
    held = arena(server).post_run(["gpqa_diamond", "livecodebench"], model="zen5-pro")
    assert held.org == "hanzo" and held.model == "zen5-pro"
    assert server.fake.requests[-1]["body"] == {"benchmarks": ["gpqa_diamond", "livecodebench"], "model": "zen5-pro"}
    got, none = held.data
    assert got.latest.run == "r1" and got.latest.score == 75 and got.latest.n == 4
    assert none.latest is None and none.harness == "hanzoai/enso-bench" and "nothing was queued" in none.note


def test_presets_echo(server):
    acc = arena(server).post_preset(Preset(name="mine", arms=["a", "b"]))
    assert acc.served_as == "enso-mine" and acc.preset.rank == ["a", "b"] and acc.preset.owner == "hanzo"


def test_research_hands_its_credential_to_the_arena(server):
    r = Research(base=server.url, api_key=HANZO, org="lux", repo=".")
    r.arena.catalog()
    q = server.fake.requests[-1]
    assert q["method"] == "GET" and q["headers"]["X-Org-Id"] == "lux"
