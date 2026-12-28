"""`hanzo-research` against the fake."""

from __future__ import annotations

import json

import pytest
from conftest import HANZO
from fake import device_id
from hanzo_research.cli import main


@pytest.fixture
def cli(server, monkeypatch, capsys):
    monkeypatch.setenv("HANZO_API_KEY", HANZO)
    monkeypatch.setenv("RESEARCH_BASE", server.url)

    def go(*argv):
        code = main(argv)
        out, err = capsys.readouterr()
        return code, (json.loads(out) if out.strip() else None), err

    return go


def run(i):
    return {
        "id": f"demo-dev-c-s{i}",
        "benchmark": "demo",
        "system": f"s{i}",
        "questions": 2,
        "answered": 2,
        "ended": "2026-10-15T00:00:00Z",
        "measures": [{"category": "all", "metric": "accuracy", "value": 0.5}],
    }


def seed(server, *rows):
    """Scored runs as the eval service files them: the ledger's own write, never a request."""
    for r in rows:
        server.fake.serve(r)


def test_post_files_definitions_and_never_a_run(cli, server, tmp_path):
    f = tmp_path / "defs.jsonl"
    f.write_text("\n".join(json.dumps({"id": f"b{i}", "metric": "accuracy"}) for i in range(3)) + "\n")
    code, out, _ = cli("post", str(f))
    assert code == 0 and out["benchmarks"]["recorded"] == 3
    n = len(server.fake.requests)
    for doc in ({"runs": [run(1)]}, {"benchmarks": [{"id": "demo"}], "runs": [run(1)]}):
        f.write_text(json.dumps(doc))
        code, out, err = cli("post", str(f))
        assert code == 2 and "a run is made by the eval service" in err
        code, out, err = cli("post", str(f), "--dry")
        assert code == 2
    assert len(server.fake.requests) == n


def test_a_plan_files_benchmarks_then_studies(cli, server, tmp_path):
    f = tmp_path / "plan.json"
    f.write_text(json.dumps({"studies": [{"id": "s1", "question": "a?"}], "benchmarks": [{"id": "demo", "metric": "accuracy"}]}))
    code, out, _ = cli("post", str(f), "--dry")
    assert code == 0 and list(out) == ["benchmarks", "studies"] and len(server.fake.requests) == 0
    code, out, _ = cli("post", str(f))
    assert [q["path"] for q in server.fake.requests] == ["/v1/research/benchmarks", "/v1/research/studies"]
    code, out, _ = cli("benchmarks")
    assert out[0]["id"] == "demo"


def test_get_grant_compare_and_no_retract(cli, server):
    seed(server, run(1), run(2))
    code, out, _ = cli("status", "demo-dev-c-s1")
    assert out["kind"] == "run" and out["data"]["completion"] == "complete"
    code, out, _ = cli("grant", "demo-dev-c-s1", "--visibility", "org", "--no-publishable")
    assert out == {"demo-dev-c-s1": 1} and server.fake.requests[-1]["body"]["publishable"] is False
    code, out, _ = cli("grant", "demo-dev-c-s1", "demo-dev-c-s2", "--visibility", "public", "--publishable")
    assert out == {"demo-dev-c-s1": 1, "demo-dev-c-s2": 1}
    code, out, _ = cli("runs", "--public", "hanzo")
    assert out["total"] == 2 and out["completion"]["complete"] == 2
    code, out, _ = cli("compare", "demo-dev-c-s1", "demo-dev-c-s2")
    assert out["comparable"] and out["deltas"][0]["change"] == 0
    with pytest.raises(SystemExit) as e:
        main(["retract", "demo-dev-c-s1", "--why", "wrong split"])
    assert e.value.code == 2


def test_eval_run_and_get_send_only_what_the_cloud_takes(cli, server):
    code, out, err = cli("eval", "run", "gpqa-diamond", "--model", "zen7", "--arm", "claude-sonnet", "--n", "50", "--study", "zen7-gpqa", "--no-wait")
    assert code == 0, err
    sent = server.fake.requests[-1]
    assert sent["method"] == "POST" and sent["path"] == "/v1/eval/runs"
    assert sent["body"] == {
        "benchmark": "gpqa-diamond",
        "model": "zen7",
        "arms": ["claude-sonnet"],
        "n": 50,
        "study": "zen7-gpqa",
    }
    assert out["status"] == "queued" and out["id"].startswith("ev-")
    code, got, err = cli("eval", "get", out["id"])
    assert code == 0 and got["status"] == "queued" and server.fake.requests[-1]["path"] == f"/v1/eval/runs/{out['id']}"
    code, _, err = cli("eval", "run", "gpqa-diamond")
    assert code == 2 and "needs --model" in err


def test_refusals_exit_nonzero_with_the_servers_sentence(cli, tmp_path):
    f = tmp_path / "bad.json"
    f.write_text(json.dumps({"title": "x"}))
    code, out, err = cli("post", str(f))
    assert code == 1 and "benchmark needs an id" in err
    code, out, err = cli("--org", "zoo", "runs")
    assert code == 1 and "not authorized for org zoo" in err
    code, out, err = cli("grant")
    assert code == 2


def test_the_shared_verbs_answer_as_the_hanzo_cli_and_the_mcp_tool_do(cli, server, tmp_path, monkeypatch):
    f = tmp_path / "plan.json"
    f.write_text(json.dumps({"studies": [{"id": "s1", "question": "a?"}, {"id": "s2", "question": "b?"}]}))
    cli("post", str(f))
    seed(server, run(1), run(2))
    code, out, _ = cli("runs", "--limit", "1", "--json")
    assert code == 0 and len(out["data"]) == 1 and out["total"] == 2 and "completion" in out
    code, out, _ = cli("studies", "--json")
    assert [x["id"] for x in out] == ["s1", "s2"]
    code, out, _ = cli("studies", "--limit", "1")
    assert [x["id"] for x in out] == ["s1"]
    code, out, _ = cli("status", "s2")
    assert out["kind"] == "study" and out["id"] == "s2" and out["data"]["id"] == "s2"
    code, out, err = cli("status", "nothing")
    assert code == 1 and "no run or study 'nothing'" in err

    code, out, _ = cli("ledger", "--limit", "5")
    assert code == 0 and out == {"data": [], "total": 0}
    code, out, _ = cli("queue")
    assert code == 0 and out == {"count": 0, "data": []}
    server.fake.machines[:] = [{"device_id": "dev_" + "a" * 32, "name": "dgx", "online": True, "runs": []}]
    code, out, _ = cli("machines")
    assert out["count"] == 1 and [m["name"] for m in out["data"]] == ["dgx"]


def test_a_word_that_is_no_verb_is_refused_in_one_line_naming_the_right_one(capsys):
    for argv, line in (
        (["get", "x"], "hanzo-research: no verb `get`; use `status`. Verbs: post, runs, studies, benchmarks"),
        (["list", "runs"], "hanzo-research: no verb `list`; use the plural noun: `runs`, `studies`"),
        (["dispatch"], "hanzo-research: no verb `dispatch`; use `run`. Verbs: post"),
        (["job"], "hanzo-research: no verb `job`; use `queue`. Verbs: post"),
        (["jobs", "get"], "hanzo-research jobs: no verb `get`; use `status`. Verbs: priority, pause, resume"),
        (["sync-wal"], "hanzo-research: no verb `sync-wal`; use `sync`. Verbs: post"),
        (["controller", "tick"], "hanzo-research controller: no verb `tick`; use `tick`. Verbs: status, validate"),
        (["frobnicate"], "hanzo-research: no verb `frobnicate`. Verbs: post, runs"),
    ):
        with pytest.raises(SystemExit) as e:
            main(argv)
        err = capsys.readouterr().err
        assert e.value.code == 2 and len(err.strip().splitlines()) == 1 and line in err, err


def test_provenance_and_arena(cli, server):
    code, out, _ = cli(
        "provenance", "--model", "m", "--weights", "sha256:" + "c" * 64, "--no-gpu", "--package", "pytest"
    )
    assert code == 0 and out["model"] == "m" and out["weights"] == "sha256:" + "c" * 64 and "pytest" in out["packages"]
    code, out, _ = cli("arena", "catalog")
    assert out[0]["id"] == "gpqa_diamond"
    code, out, _ = cli("arena", "compare", "a", "b", "--benchmark", "livecodebench")
    assert out["benchmark"] == "livecodebench"
    code, out, _ = cli("arena", "leaderboard")
    assert out["rows"] == []


def test_schedule_create_is_idempotent(cli, server):
    code1, out1, err1 = cli(
        "schedule",
        "create",
        "--id",
        "zen7-idem-sched",
        "--interval",
        "2h",
        "--target",
        "dgx",
        "--max-compute-seconds",
        "900",
        "--command",
        "echo tick",
    )
    assert code1 == 0, err1
    assert out1["deduplicated"] is False

    # Re-creating identical schedule is a safe no-op returning deduplicated=True.
    posts_before = len([q for q in server.fake.requests if q["method"] == "POST" and "/schedules" in q["path"]])
    code2, out2, err2 = cli(
        "schedule",
        "create",
        "--id",
        "zen7-idem-sched",
        "--interval",
        "2h",
        "--target",
        "dgx",
        "--max-compute-seconds",
        "900",
        "--command",
        "echo   tick ",
    )
    assert code2 == 0, err2
    posts_after = len([q for q in server.fake.requests if q["method"] == "POST" and "/schedules" in q["path"]])
    assert posts_after == posts_before
    assert out2["deduplicated"] is True
    assert out2["already_exists"] is True

    # Conflicting spec fails loudly with actionable remediation.
    code3, _, err3 = cli(
        "schedule",
        "create",
        "--id",
        "zen7-idem-sched",
        "--interval",
        "1h",
        "--target",
        "dgx",
        "--max-compute-seconds",
        "900",
        "--command",
        "echo tick",
    )
    assert code3 == 1
    assert "already exists" in err3 and "schedule delete" in err3


def _ledger_experiment(i: int):
    from hanzo_research import (
        CorrectnessChecks,
        ExperimentRecordV2,
        HardwareSpec,
        StatisticalComparison,
        WorkloadManifest,
    )

    return ExperimentRecordV2(
        project="default",
        study=f"parity-study-{i}",
        objective="verify ledger default dir and limit",
        hypothesis="candidate beats baseline",
        experiment_id=f"exp-parity-{i}",
        repo="hanzoai/python-sdk",
        commit="deadbeef",
        artifact_hashes={"trace": "a" * 64},
        hardware=HardwareSpec(host="dgx", backend="CPU"),
        workload_manifest=WorkloadManifest(manifest_id=f"m-{i}", dataset="demo"),
        baseline={"mean": 1.0, "n": 3},
        candidate={"mean": 1.5, "n": 3},
        statistical_comparison=StatisticalComparison(
            metric="speedup",
            n=3,
            baseline_mean=1.0,
            candidate_mean=1.5,
            delta=0.5,
            ratio=1.5,
            verdict="proven",
        ),
        correctness=CorrectnessChecks(parity_passed=True, safety_passed=True, memory_integrity_passed=True),
        raw_samples={"baseline": [1.0, 1.0, 1.0], "candidate": [1.5, 1.5, 1.5]},
        conclusion="candidate wins",
    )


def test_sync_defaults_to_the_home_ledger_and_ledger_reads_the_cloud(cli, server, monkeypatch, tmp_path):
    from hanzo_research import LocalResearchLedger

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("HANZO_RESEARCH_DIR", raising=False)
    ledger = LocalResearchLedger(tmp_path / ".hanzo" / "research")
    for i in range(3):
        ledger.record_experiment(_ledger_experiment(i), artifacts={"trace": b'{"ok":true}'})

    code, out, err = cli("sync")
    assert code == 0, err
    assert len(out) == 3

    code, out, err = cli("ledger")
    assert code == 0, err
    assert "data" in out

    code, out, err = cli("query", "--dir", str(tmp_path / ".hanzo" / "research"), "--limit", "1")
    assert code == 0, err
    assert len(out) == 1


def test_plural_nouns_query_limit_and_status(cli, server, tmp_path):
    from hanzo_research import Research

    plan_doc = {
        "benchmarks": [{"id": f"bench-{i}", "metric": "accuracy"} for i in range(3)],
        "studies": [{"id": f"study-{i}", "title": f"Study {i}"} for i in range(3)],
    }
    f = tmp_path / "plan.json"
    f.write_text(json.dumps(plan_doc))
    seed(server, *({**run(i), "study": f"study-{i}"} for i in range(3)))
    code, _, err = cli("post", str(f))
    assert code == 0, err

    client = Research(base=server.url, api_key=HANZO, repo=".")
    client.ingest(
        experiments=[
            {"id": f"cloud-exp-{i}", "kind": "bench", "subject": "hanzoai/python-sdk", "meta": {"verdict": "proven"}}
            for i in range(3)
        ]
    )

    code, out, err = cli("runs", "--limit", "2")
    assert code == 0, err
    assert len(out["data"]) == 2 and out["total"] == 3

    code, out, err = cli("studies", "--limit", "2")
    assert code == 0, err
    assert len(out) == 2

    code, out, err = cli("benchmarks", "--limit", "1")
    assert code == 0, err
    assert len(out) == 1

    code, out, err = cli("query", "--limit", "2")
    assert code == 0, err
    assert len(out) == 2

    code, out, err = cli("studies")
    assert code == 0, err
    assert len(out) == 3

    code, out, err = cli("studies", "--id", "study-1")
    assert code == 0, err
    assert [s["id"] for s in out] == ["study-1"]

    code, out, err = cli("studies", "--project", "default", "--limit", "2")
    assert code == 0, err
    assert len(out) == 2

    code, out, err = cli("studies", "--project", "nonexistent")
    assert code == 0, err
    assert out == []

    code, out, err = cli("runs", "--benchmark", "demo", "--system", "s1")
    assert code == 0, err
    assert [r["id"] for r in out["data"]] == ["demo-dev-c-s1"]

    code, out, err = cli("runs", "--study", "study-0", "--completion", "complete")
    assert code == 0, err
    assert [r["id"] for r in out["data"]] == ["demo-dev-c-s0"]

    code, out, err = cli("runs", "--id", "demo-dev-c-s2")
    assert code == 0, err
    assert [r["id"] for r in out["data"]] == ["demo-dev-c-s2"]

    code, out, err = cli("runs", "--limit", "2")
    assert code == 0, err
    assert len(out["data"]) == 2 and out["total"] == 3

    code, made, err = cli("run", "--kind", "test", "--target", "dgx", "--command", "echo status-check")
    assert code == 0, err

    code, out, err = cli("status", "demo-dev-c-s0")
    assert code == 0, err
    assert out["kind"] == "run" and out["id"] == "demo-dev-c-s0" and out["data"]["completion"] == "complete"

    code, out, err = cli("status", "study-1")
    assert code == 0, err
    assert out["kind"] == "study" and out["id"] == "study-1"

    code, out, err = cli("status", made["run_id"])
    assert code == 0, err
    assert out["kind"] == "run" and out["id"] == made["run_id"] and out["data"]["state"] == "queued"

    code, out, err = cli("status", "missing-id-xyz")
    assert code == 1 and "no run or study" in err


def test_sync_honors_hanzo_research_dir_env_and_a_negative_limit_is_refused(cli, monkeypatch, tmp_path):
    from hanzo_research import LocalResearchLedger

    env_dir = tmp_path / "custom-research-dir"
    ledger = LocalResearchLedger(env_dir)
    for i in range(3):
        ledger.record_experiment(_ledger_experiment(i), artifacts={"trace": b'{"ok":true}'})
    monkeypatch.setenv("HANZO_RESEARCH_DIR", str(env_dir))

    code, out, err = cli("sync")
    assert code == 0, err
    assert len(out) == 3

    code, _, err = cli("ledger", "--limit", "-1")
    assert code == 2 and "non-negative" in err


def test_limit_forwarding_and_one_spelling(cli, server, tmp_path):
    from hanzo_research import Research

    plan_doc = {
        "studies": [{"id": f"study-{i}", "title": f"Study {i}"} for i in range(3)],
    }
    f = tmp_path / "plan.json"
    f.write_text(json.dumps(plan_doc))
    seed(server, *({**run(i), "study": f"study-{i}"} for i in range(3)))
    assert cli("post", str(f))[0] == 0

    client = Research(base=server.url, api_key=HANZO, repo=".")
    client.ingest(
        experiments=[
            {
                "id": f"cloud-exp-{i}",
                "kind": "bench",
                "subject": "hanzoai/python-sdk",
                "meta": {"verdict": "proven" if i % 2 == 0 else "refuted"},
            }
            for i in range(4)
        ]
    )

    # Forwarding `limit` query parameter on list / runs / studies / query.
    code, out, err = cli("runs", "--limit", "2")
    assert code == 0, err
    assert len(out["data"]) == 2 and out["total"] == 3
    assert server.fake.requests[-1]["query"].get("limit") == "2"

    code, out, err = cli("studies", "--limit", "2")
    assert code == 0, err
    assert len(out) == 2
    assert server.fake.requests[-1]["query"].get("limit") == "2"

    code, out, err = cli("query", "--limit", "2")
    assert code == 0, err
    assert len(out) == 2
    assert server.fake.requests[-1]["query"].get("limit") == "2"

    code, out, err = cli("query", "--verdict", "proven", "--limit", "2")
    assert code == 0, err
    assert len(out) == 2 and all(r["meta"]["verdict"] == "proven" for r in out)

    # One spelling: the singular words are refused, not aliases.
    for word in ("study", "run", "machine", "job"):
        with pytest.raises(SystemExit):
            cli(word)


def test_jobs_controls_and_missions(cli, server):
    code, out, err = cli("jobs", "priority", "--id", "job-1", "--tier", "p1", "--reason", "urgent")
    assert code == 0, err
    assert out["action"] == "priority" and out["tier"] == "p1"
    for verb in ("pause", "resume", "retry"):
        code, out, err = cli("jobs", verb, "--id", "job-1")
        assert code == 0, err
        assert out["action"] == verb
    code, out, err = cli("jobs", "drain", "--id", "dgx", "--reason", "maintenance")
    assert code == 0, err
    assert out == {"worker": "dgx", "paused": True, "reason": "maintenance"}
    code, out, err = cli("jobs", "priority", "--id", "job-1")
    assert code != 0 and "needs --tier" in err

    code, out, err = cli(
        "missions", "create", "--id", "zen7-qsa", "--title", "Zen7 QSA 32K",
        "--weights-repo", "zenlm/zen7-35b-a3b", "--engine-commit", "7281168bc",
    )
    assert code == 0, err
    assert out["id"] == "zen7-qsa" and out["visibility"] == "public" and out["engine_commit"] == "7281168bc"
    code, out, err = cli(
        "missions", "submit", "--id", "zen7-qsa", "--task-id", "t1", "--run-id", "run-1",
        "--base-model-sha256", "sha256:abc", "--metrics", '{"tok_s": 120.5}',
    )
    assert code == 0, err
    assert out["action"] == "submit" and out["metrics"] == {"tok_s": 120.5}


def test_run_queue_status_and_cancel_are_science_runs(cli, server):
    code, made, err = cli("run", "--kind", "test", "--target", "dgx", "--command", "make test", "--artifact", "out.xml")
    assert code == 0, err
    assert made["dispatched"] is True and made["machine"] == "dgx"
    asked = server.fake.requests[-1]
    assert (asked["method"], asked["path"]) == ("POST", "/v1/science/runs")
    assert asked["body"] == {
        "dispatch": True,
        "kind": "test",
        "command": "make test",
        "target": "dgx",
        "artifact_paths": ["out.xml"],
    }

    code, queue, err = cli("queue", "--kind", "test")
    assert code == 0, err
    assert [r["run_id"] for r in queue["data"]] == [made["run_id"]]

    code, one, err = cli("status", made["run_id"])
    assert code == 0, err
    assert one["kind"] == "run" and one["data"]["state"] == "queued"

    code, gone, err = cli("cancel", made["run_id"], "--reason", "superseded")
    assert code == 0, err
    assert gone["run_id"] == made["run_id"]
    assert server.fake.queue[made["run_id"]]["state"] == "canceled"


def test_run_wait_returns_the_ended_run(cli, server):
    code, done, err = cli("run", "--kind", "build", "--command", "make", "--wait")
    assert code == 0, err
    assert done["state"] == "completed" and done["exit_code"] == 0
    assert server.fake.sse_streams_opened == 1
