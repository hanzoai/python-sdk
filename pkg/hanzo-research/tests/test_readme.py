"""The README's worked example runs as written, against the fake, and the docs page shows the same code."""

from __future__ import annotations

import os
import re
import time
import types

from conftest import HANZO

from hanzo_research import eval as cloud

HERE = os.path.dirname(__file__)
README = os.path.join(HERE, "..", "README.md")
DOCS = os.path.join(HERE, "..", "..", "..", "docs", "content", "docs", "research.mdx")


def example(path: str) -> str:
    text = open(path, encoding="utf-8").read()
    return re.search(r"## Worked example.*?```python\n(.*?)```", text, re.S).group(1)


def test_the_worked_example_runs_on_the_cloud_and_reads_back(server, monkeypatch, capsys):
    monkeypatch.setenv("HANZO_API_KEY", HANZO)
    monkeypatch.setenv("RESEARCH_BASE", server.url)
    monkeypatch.setattr(cloud, "time", types.SimpleNamespace(sleep=lambda s: None, monotonic=time.monotonic))
    exec(compile(example(README), "README.md", "exec"), {"__name__": "example"})  # noqa: S102
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines[0].split()[0] == "complete" and float(lines[0].split()[1]) > 0
    assert lines[1].split()[0] == "complete" and float(lines[1].split()[1]) > 0
    paths = [(q["method"], q["path"]) for q in server.fake.requests]
    assert paths == [
        ("POST", "/v1/eval/runs"),
        ("GET", "/v1/eval/runs/ev-1"),
        ("GET", "/v1/eval/runs/ev-1"),
        ("GET", "/v1/eval/runs/ev-1"),
        ("GET", "/v1/research/runs"),
        ("POST", "/v1/research/grants"),
        ("GET", "/v1/research/runs"),
    ]
    assert server.fake.requests[0]["body"] == {
        "benchmark": "gpqa-diamond",
        "model": "zen7",
        "arms": [{"model": "claude-sonnet"}],
        "n": 100,
    }


def test_the_docs_page_shows_the_same_example():
    assert example(DOCS) == example(README)
