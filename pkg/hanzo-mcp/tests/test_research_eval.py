"""The `research` tool starts an eval run by naming a benchmark and a model; it files no run."""

from __future__ import annotations

import json
import asyncio
import inspect

from hanzo_mcp.tools import canonical
from hanzo_mcp.tools.canonical import ResearchTool


def call(monkeypatch, **params):
    sent = []

    def http(method, url, body=None, token=None, **kw):
        sent.append((method, url, body))
        return {"id": "ev-1", "status": "queued"}

    monkeypatch.delenv("RESEARCH_BASE", raising=False)
    monkeypatch.setattr(canonical, "resolve_hanzo_token", lambda: "tok")
    monkeypatch.setattr(canonical, "resolve_hanzo_api_base", lambda: "https://api.example/v1")
    monkeypatch.setattr(canonical, "_http_json", http)
    out = asyncio.run(ResearchTool().call(None, **params))
    return sent, json.loads(out)


def test_eval_posts_only_what_the_cloud_takes(monkeypatch):
    sent, out = call(monkeypatch, action="eval", benchmark="gpqa-diamond", model="zen7", arms=["m"], n=100, study="zen7-gpqa")
    assert sent == [
        (
            "POST",
            "https://api.example/v1/eval/runs",
            {"benchmark": "gpqa-diamond", "model": "zen7", "arms": ["m"], "n": 100, "study": "zen7-gpqa"},
        )
    ]
    assert out["ok"] is True and out["data"]["id"] == "ev-1"


def test_eval_reads_one_run_by_id(monkeypatch):
    sent, _ = call(monkeypatch, action="eval", id="ev-1")
    assert sent == [("GET", "https://api.example/v1/eval/runs/ev-1", None)]


def test_a_payload_is_never_posted_to_the_ledger(monkeypatch):
    for params in (
        {"action": "start", "payload": {"id": "x", "benchmark": "b", "measures": [{"value": 1}]}},
        {"action": "start", "kind": "runs", "payload": {"score": 1}},
        {"action": "eval", "payload": {"score": 1}},
    ):
        sent, _ = call(monkeypatch, **params)
        assert sent == []
    sent, _ = call(monkeypatch, action="eval", benchmark="b", model="m", payload={"score": 1}, score=1, when="now")
    assert sent[0][2] == {"benchmark": "b", "model": "m"}


def test_the_tool_signature_has_no_payload_score_or_time():
    class Server:
        def tool(self, **kw):
            return lambda fn: setattr(self, "fn", fn) or fn

    s = Server()
    ResearchTool().register(s)
    assert list(inspect.signature(s.fn).parameters) == [
        "action",
        "query",
        "id",
        "org",
        "benchmark",
        "model",
        "arms",
        "n",
        "candidate",
        "hypothesis",
        "study",
        "ctx",
    ]
