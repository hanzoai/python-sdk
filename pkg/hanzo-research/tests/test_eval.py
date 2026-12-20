"""The client can ask for a scored run and read it; it has no way to send a score, an item, an answer or a time."""

from __future__ import annotations

import re
import pathlib
import inspect

import pytest
from conftest import HANZO

import hanzo_research
from hanzo_research import Arena, Error, Invalid, Missing, Research, Run, eval as cloud
from hanzo_research.eval import Eval, EvalRun

DIGEST = "sha256:" + "ab" * 32
ASKS = ["benchmark", "model", "arms", "n", "candidate", "hypothesis"]


def names(fn):
    return [p for p in inspect.signature(fn).parameters if p != "self"]


class Stub:
    """A transport that records what is sent and answers what it is told, in order."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def post(self, path, body=None, **kw):
        self.calls.append(("POST", path, body))
        return self.answers.pop(0)

    def get(self, path, params=None):
        self.calls.append(("GET", path, params))
        return self.answers.pop(0)


def client(server):
    return Research(base=server.url, api_key=HANZO, repo=".")


def test_no_parameter_takes_a_score_an_item_an_answer_or_a_time():
    assert names(Eval.run) == [*ASKS, "wait", "poll", "timeout"]
    assert names(cloud.run) == [*ASKS, "wait"]
    assert names(cloud.body) == ASKS
    assert names(Eval.get) == names(cloud.get) == ["id"]
    assert names(Eval.wait) == ["id", "poll", "timeout"]
    assert names(cloud.wait) == ["id", "poll", "timeout"]
    forbidden = re.compile(
        r"score|item|gold|answer|completion|prompt|when|ended|created|stamp|^ts$|seq|receipt|measure|correct|"
        r"accuracy|holdout|provenance|replicat|signed|sealed|attest|decontam|served|^k$|lo$|hi$|p_value",
        re.I,
    )
    for fn in (Eval.run, cloud.run, cloud.body, Eval.get, Eval.wait, cloud.wait):
        assert not [p for p in names(fn) if forbidden.search(p)], fn


def test_the_client_has_no_door_that_files_a_run_or_a_claim():
    assert not hasattr(Research, "record_run") and not hasattr(Research, "measure")
    assert not hasattr(hanzo_research, "measure") and not hasattr(Run, "put") and not hasattr(Arena, "post_claims")
    assert names(Research.record) == ["benchmarks", "studies", "papers"]
    with pytest.raises(TypeError):
        Research(transport=Stub()).record(runs=[{"id": "x", "benchmark": "b"}])
    with pytest.raises(TypeError):
        hanzo_research.record(runs=[])
    src = pathlib.Path(hanzo_research.__file__).parent
    for f in src.glob("*.py"):
        text = f.read_text(encoding="utf-8")
        assert not re.search(r"""post\([^)]*(research|science)/runs""", text), f.name


def test_the_body_is_exactly_what_was_asked():
    stub = Stub({"id": "ev-1", "status": "queued"})
    got = Eval(stub).run("gpqa-diamond", "zen7", wait=False)
    assert stub.calls == [("POST", "/v1/eval/runs", {"benchmark": "gpqa-diamond", "model": "zen7"})]
    assert (got.id, got.status) == ("ev-1", "queued")

    stub = Stub({"id": "ev-2", "status": "queued"})
    Eval(stub).run(
        " gpqa-diamond ",
        "zen7",
        arms=["claude-sonnet", {"model": "gpt", "provider": "openai"}],
        n=100,
        candidate=DIGEST,
        hypothesis=DIGEST,
        wait=False,
    )
    assert stub.calls == [
        (
            "POST",
            "/v1/eval/runs",
            {
                "benchmark": "gpqa-diamond",
                "model": "zen7",
                "arms": [{"model": "claude-sonnet"}, {"model": "gpt", "provider": "openai"}],
                "n": 100,
                "candidate": DIGEST,
                "hypothesis": DIGEST,
            },
        )
    ]


@pytest.mark.parametrize(
    "kw",
    [
        {"arms": [{"model": "m", "score": 0.9}]},
        {"arms": [{"model": "m", "items": [1, 2]}]},
        {"arms": [{"model": "m", "when": "2026-01-01T00:00:00Z"}]},
        {"arms": [{"provider": "p"}]},
        {"arms": [{"model": ""}]},
        {"arms": [{"model": "m", "completion": "A"}]},
        {"arms": [3]},
        {"n": 0},
        {"n": -5},
        {"n": True},
        {"n": 1.5},
        {"n": "100"},
        {"candidate": "abc"},
        {"candidate": "sha256:" + "AB" * 32},
        {"hypothesis": "sha256:short"},
        {"hypothesis": 7},
    ],
)
def test_what_is_not_a_run_is_refused_before_any_request(kw):
    stub = Stub()
    with pytest.raises(Invalid):
        Eval(stub).run("gpqa-diamond", "zen7", **kw)
    assert stub.calls == []


@pytest.mark.parametrize("bench, model", [("", "m"), ("b", ""), ("  ", "m"), (None, "m"), ("b", None), (3, "m")])
def test_a_run_names_a_benchmark_and_a_model(bench, model):
    stub = Stub()
    with pytest.raises(Invalid):
        Eval(stub).run(bench, model)
    assert stub.calls == []


def test_no_keyword_the_signature_lacks_is_accepted():
    for bad in ("score", "items", "gold", "completions", "when", "created_at", "receipt", "measures", "holdout_blind"):
        with pytest.raises(TypeError):
            Eval(Stub()).run("b", "m", **{bad: 1})
        with pytest.raises(TypeError):
            cloud.body("b", "m", **{bad: 1})


def done(status="complete"):
    return {
        "id": "ev-1",
        "status": status,
        "benchmark": "gpqa-diamond",
        "created_at": "2026-12-20T00:00:00Z",
        "n": 198,
        "arms": [
            {
                "name": "zen7",
                "model": "zen7",
                "kind": "engine",
                "served": {"kind": "engine", "digest": "d" * 64},
                "attested": True,
                "n": 198,
                "answered": 198,
                "k": 120,
                "accuracy": 0.606,
                "lo": 0.54,
                "hi": 0.67,
            }
        ],
        "paired": None,
        "ledger": {"runs": ["r1"], "receipt": DIGEST},
        "flags": {"sealed": True, "signed": True},
    }


def test_run_polls_until_the_run_is_terminal(monkeypatch):
    sleeps = []
    monkeypatch.setattr(cloud.time, "sleep", sleeps.append)
    stub = Stub({"id": "ev-1", "status": "queued"}, {"id": "ev-1", "status": "queued"}, {"id": "ev-1", "status": "running"}, done())
    got = Eval(stub).run("gpqa-diamond", "zen7", poll=0.5)
    assert [c[:2] for c in stub.calls] == [("POST", "/v1/eval/runs")] + [("GET", "/v1/eval/runs/ev-1")] * 3
    assert sleeps == [0.5, 0.5] and got.done and got.status == "complete"
    arm = got.arms[0]
    assert (arm.k, arm.accuracy, arm.served.kind, arm.served.digest, arm.served.identity) == (120, 0.606, "engine", "d" * 64, None)
    assert got.flags.sealed is True and got.flags.holdout_blind is None and got.paired is None
    assert got.ledger.runs == ["r1"] and got.ledger.receipt == DIGEST


@pytest.mark.parametrize("status", ["complete", "partial", "failed"])
def test_each_terminal_status_ends_the_wait(status):
    stub = Stub({"id": "ev-1"}, {"id": "ev-1", "status": status})
    assert Eval(stub).run("b", "m").status == status
    assert len(stub.calls) == 2


def test_there_is_no_default_limit_and_a_timeout_is_opt_in(monkeypatch):
    assert inspect.signature(Eval.run).parameters["timeout"].default is None
    assert inspect.signature(Eval.wait).parameters["timeout"].default is None
    monkeypatch.setattr(cloud.time, "sleep", lambda s: None)
    stub = Stub(*[{"id": "ev-1", "status": "running"}] * 50, done())
    assert Eval(stub).wait("ev-1").done and len(stub.calls) == 51
    with pytest.raises(Error, match="still running after 0s"):
        Eval(Stub(*[{"id": "ev-1", "status": "running"}] * 3)).wait("ev-1", timeout=0)


def test_an_answer_with_no_id_is_an_error_not_a_run():
    with pytest.raises(Error, match="no run id"):
        Eval(Stub({"status": "queued"})).run("b", "m")


@pytest.mark.parametrize("bad", ["", "a/b", "../x", "x y", "a" * 129, 7, None])
def test_get_takes_an_id_and_nothing_that_walks_a_path(bad):
    stub = Stub()
    with pytest.raises(Invalid):
        Eval(stub).get(bad)
    assert stub.calls == []


def test_a_read_has_no_item_prompt_answer_or_completion():
    fields = set(EvalRun().dump()) | set(EvalRun.load(done()).arms[0].dump())
    assert not [f for f in fields if re.search(r"item|prompt|gold|expected|completion|answer_text|question", f)]
    got = EvalRun.load({**done(), "items": [{"q": "x"}], "gold": "A", "completion": "B"})
    assert "items" not in got.dump() and "gold" not in got.dump() and "completion" not in got.dump()


def test_on_the_wire_through_the_fake(server, monkeypatch):
    monkeypatch.setattr(cloud.time, "sleep", lambda s: None)
    r = client(server)
    got = r.eval.run("gpqa-diamond", "zen7", arms=[{"model": "claude-sonnet", "provider": "anthropic"}], n=50)
    sent = server.fake.requests[0]
    assert sent["method"] == "POST" and sent["path"] == "/v1/eval/runs"
    assert sent["body"] == {"benchmark": "gpqa-diamond", "model": "zen7", "arms": [{"model": "claude-sonnet", "provider": "anthropic"}], "n": 50}
    assert sent["headers"]["Authorization"] == f"Bearer {HANZO}"
    assert got.status == "complete" and got.n == 50 and [a.model for a in got.arms] == ["zen7", "claude-sonnet"]
    assert got.paired.a == "zen7" and got.paired.mcnemar_p == 1.0
    assert r.get_run(got.ledger.runs[0]).system == "zen7"
    assert r.runs().total == 2


def test_the_server_refuses_what_the_client_cannot_say(server):
    t = client(server).http
    base = {"benchmark": "gpqa-diamond", "model": "zen7"}
    for extra in ({"score": 0.9}, {"items": [1]}, {"when": "2026-01-01T00:00:00Z"}, {"receipt": DIGEST}, {"measures": []}):
        with pytest.raises(Invalid, match="nothing else") as e:
            t.post("/v1/eval/runs", {**base, **extra})
        assert e.value.status == 422
    with pytest.raises(Invalid, match="unknown benchmark"):
        t.post("/v1/eval/runs", {"benchmark": "nope", "model": "m"})


def test_another_orgs_run_is_missing(server, monkeypatch):
    monkeypatch.setattr(cloud.time, "sleep", lambda s: None)
    mine = client(server).eval.run("gpqa-diamond", "zen7", wait=False)
    other = Research(base=server.url, api_key=HANZO, org="lux", repo=".")
    with pytest.raises(Missing):
        other.eval.get(mine.id)
    assert client(server).eval.get(mine.id).id == mine.id
