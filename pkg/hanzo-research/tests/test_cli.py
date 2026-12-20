"""`hanzo-research` against the fake."""

from __future__ import annotations

import json

import pytest
from conftest import HANZO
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


def test_post_a_jsonl_file_and_grant(cli, server, tmp_path):
    f = tmp_path / "runs.jsonl"
    f.write_text("\n".join(json.dumps(run(i)) for i in range(3)) + "\n")
    code, out, _ = cli("post", str(f), "--grant", "public", "--publishable")
    assert code == 0 and out["runs"]["recorded"] == 3
    assert out["granted"] == {f"demo-dev-c-s{i}": 1 for i in range(3)}
    code, out, _ = cli("list", "runs", "--public", "hanzo")
    assert out["total"] == 3 and out["completion"]["complete"] == 3


def test_a_plan_files_benchmarks_before_runs(cli, server, tmp_path):
    f = tmp_path / "plan.json"
    f.write_text(json.dumps({"runs": [run(1)], "benchmarks": [{"id": "demo", "metric": "accuracy"}]}))
    code, out, _ = cli("post", str(f), "--dry")
    assert code == 0 and list(out) == ["benchmarks", "runs"] and len(server.fake.requests) == 0
    code, out, _ = cli("post", str(f))
    assert [q["path"] for q in server.fake.requests] == ["/v1/research/benchmarks", "/v1/research/runs"]
    code, out, _ = cli("list", "benchmarks")
    assert out[0]["id"] == "demo"


def test_get_grant_retract_compare(cli, server, tmp_path):
    f = tmp_path / "two.json"
    f.write_text(json.dumps([run(1), run(2)]))
    cli("post", str(f))
    code, out, _ = cli("get", "demo-dev-c-s1")
    assert out["completion"] == "complete"
    code, out, _ = cli("grant", "demo-dev-c-s1", "--visibility", "org", "--no-publishable")
    assert out == {"demo-dev-c-s1": 1} and server.fake.requests[-1]["body"]["publishable"] is False
    code, out, _ = cli("compare", "demo-dev-c-s1", "demo-dev-c-s2")
    assert out["comparable"] and out["deltas"][0]["change"] == 0
    code, out, _ = cli("retract", "demo-dev-c-s1", "--why", "wrong split")
    assert out["recorded"] == 1
    code, out, err = cli("get", "demo-dev-c-s1")
    assert code == 1 and "no canonical run" in err


def test_refusals_exit_nonzero_with_the_servers_sentence(cli, tmp_path):
    f = tmp_path / "bad.json"
    f.write_text(json.dumps({"id": "x"}))
    code, out, err = cli("post", str(f))
    assert code == 1 and "run needs an id and a benchmark" in err
    code, out, err = cli("--org", "zoo", "list", "runs")
    assert code == 1 and "cannot act in org zoo" in err
    code, out, err = cli("grant")
    assert code == 2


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


def test_dispatch_separates_worker_budget_and_client_wait_timeout(cli, server):
    code, out, err = cli(
        "dispatch",
        "--target",
        "dgx",
        "--backend",
        "CUDA",
        "--max-compute-seconds",
        "900",
        "--timeout-sec",
        "120",
        "--command",
        "echo ok",
    )
    assert code == 0, err
    assert out["worker_budget_seconds"] == 900
    assert out["client_wait_timeout_seconds"] is None
    assert out["input"]["max_compute_seconds"] == 900
    post_reqs = [q for q in server.fake.requests if q["method"] == "POST" and "/activities" in q["path"]]
    assert post_reqs, server.fake.requests
    assert post_reqs[-1]["body"]["input"]["max_compute_seconds"] == 900
    assert post_reqs[-1]["body"]["startToCloseTimeout"] == "900s"


def test_dispatch_prevents_inflight_duplicates_and_normalizes_whitespace(cli, server):
    code1, out1, err1 = cli(
        "dispatch",
        "--target",
        "dgx",
        "--backend",
        "CUDA",
        "--max-compute-seconds",
        "900",
        "--sandbox",
        "workspace",
        "--study",
        "methods-cross-agent-science-v1",
        "--hypothesis",
        "sha256:abc",
        "--command",
        "echo   hello   world  ",
    )
    assert code1 == 0, err1
    assert out1["deduplicated"] is False
    assert out1["existing"] is False
    assert out1["input"]["sandbox"] == "workspace"
    assert out1["input"]["study_id"] == "methods-cross-agent-science-v1"
    assert out1["input"]["hypothesis_id"] == "sha256:abc"
    jid = out1["id"]
    server.fake.workflow_jobs[("gpu-jobs", jid)]["forced_status"] = "ACTIVITY_TASK_STATE_STARTED"

    # Second call with cosmetic whitespace differences must attach to the existing in-flight job, not POST again.
    posts_before = len([q for q in server.fake.requests if q["method"] == "POST" and "/activities" in q["path"]])
    code2, out2, err2 = cli(
        "dispatch",
        "--target",
        "dgx",
        "--backend",
        "CUDA",
        "--max-compute-seconds",
        "900",
        "--sandbox",
        "workspace",
        "--study",
        "methods-cross-agent-science-v1",
        "--hypothesis",
        "sha256:abc",
        "--command",
        "echo hello world",
    )
    assert code2 == 0, err2
    posts_after = len([q for q in server.fake.requests if q["method"] == "POST" and "/activities" in q["path"]])
    assert posts_after == posts_before, "duplicate POST must be prevented"
    assert out2["deduplicated"] is True
    assert out2["existing"] is True
    assert out2["dedup_reason"] == "attached_to_inflight_activity"
    assert out2["id"] == jid

    # Dry-run sees the active duplicate with zero side effects.
    code3, out3, err3 = cli(
        "dispatch",
        "--target",
        "dgx",
        "--backend",
        "CUDA",
        "--max-compute-seconds",
        "900",
        "--sandbox",
        "workspace",
        "--study",
        "methods-cross-agent-science-v1",
        "--hypothesis",
        "sha256:abc",
        "--dry-run",
        "--command",
        "echo hello world",
    )
    assert code3 == 0, err3
    assert out3["dry_run"] is True
    assert out3["would_dispatch"] is False
    assert out3["deduplicated"] is True
    assert out3["id"] == jid

    # Once generation 1 completes, a non-keyed rerun advances cleanly to -g2.
    server.fake.workflow_jobs[("gpu-jobs", jid)]["forced_status"] = "ACTIVITY_TASK_STATE_COMPLETED"
    code4, out4, err4 = cli(
        "dispatch",
        "--target",
        "dgx",
        "--backend",
        "CUDA",
        "--max-compute-seconds",
        "900",
        "--sandbox",
        "workspace",
        "--study",
        "methods-cross-agent-science-v1",
        "--hypothesis",
        "sha256:abc",
        "--command",
        "echo hello world",
    )
    assert code4 == 0, err4
    assert out4["deduplicated"] is False
    assert out4["id"] == f"{jid}-g2"

    # --force-new intentionally bypasses active dedup when requested.
    server.fake.workflow_jobs[("gpu-jobs", out4["id"])]["forced_status"] = "ACTIVITY_TASK_STATE_STARTED"
    code5, out5, err5 = cli(
        "dispatch",
        "--target",
        "dgx",
        "--backend",
        "CUDA",
        "--max-compute-seconds",
        "900",
        "--sandbox",
        "workspace",
        "--study",
        "methods-cross-agent-science-v1",
        "--hypothesis",
        "sha256:abc",
        "--force-new",
        "--command",
        "echo hello world",
    )
    assert code5 == 0, err5
    assert out5["deduplicated"] is False
    assert out5["id"] != out4["id"]


def test_dispatch_explicit_idempotency_key_reuses_completed_and_retries_failed(cli, server):
    code1, out1, err1 = cli(
        "dispatch",
        "--target",
        "dgx",
        "--idempotency-key",
        "hyp-19237-hanzod-unit",
        "--command",
        "cargo test -p hanzod --bin hanzod",
    )
    assert code1 == 0, err1
    assert out1["deduplicated"] is False
    assert out1["id"].startswith("idem-")
    jid = out1["id"]

    # Mark COMPLETED -> second call with same key must reuse completed result even with --wait.
    server.fake.workflow_jobs[("gpu-jobs", jid)]["forced_status"] = "ACTIVITY_TASK_STATE_COMPLETED"
    posts_before = len([q for q in server.fake.requests if q["method"] == "POST" and "/activities" in q["path"]])
    code2, out2, err2 = cli(
        "dispatch",
        "--target",
        "dgx",
        "--key",
        "hyp-19237-hanzod-unit",
        "--wait",
        "--command",
        "cargo test -p hanzod --bin hanzod",
    )
    assert code2 == 0, err2
    posts_after = len([q for q in server.fake.requests if q["method"] == "POST" and "/activities" in q["path"]])
    assert posts_after == posts_before
    assert out2["deduplicated"] is True
    assert out2["dedup_reason"] == "reused_completed_idempotent_result"
    assert out2["id"] == jid

    # Mark FAILED -> retry with same key advances cleanly to -r2 so a failed run never bricks the key.
    server.fake.workflow_jobs[("gpu-jobs", jid)]["forced_status"] = "ACTIVITY_TASK_STATE_FAILED"
    code3, out3, err3 = cli(
        "dispatch",
        "--target",
        "dgx",
        "--key",
        "hyp-19237-hanzod-unit",
        "--command",
        "cargo test -p hanzod --bin hanzod",
    )
    assert code3 == 0, err3
    assert out3["deduplicated"] is False
    assert out3["id"] == f"{jid}-r2"


def test_schedule_create_is_idempotent_and_jobs_cli_inspects_queue(cli, server):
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

    # `jobs list --active` and `jobs get --id` work cleanly.
    c_disp, disp, _ = cli("dispatch", "--target", "dgx", "--command", "echo queued")
    assert c_disp == 0
    server.fake.workflow_jobs[("gpu-jobs", disp["id"])]["forced_status"] = "ACTIVITY_TASK_STATE_SCHEDULED"
    c_list, jobs_out, err_list = cli("jobs", "list", "--active", "--target", "dgx")
    assert c_list == 0, err_list
    assert any(j["id"] == disp["id"] for j in jobs_out)
    c_get, one_job, err_get = cli("jobs", "get", "--id", disp["id"])
    assert c_get == 0, err_get
    assert one_job["id"] == disp["id"]


def test_a_scheduled_job_says_why_it_waits(cli, server):
    def machine(name, status, backends, busy=""):
        row = {"id": name, "hostname": name, "status": status, "backends": backends}
        return {**row, "busy": True, "busy_reason": busy} if busy else row

    server.fake.fleet_workers[:] = [
        machine("dgx", "online", ["CUDA"], "storage_admission: i/o pressure 31% over 60s"),
        machine("evo", "offline", ["ROCM"]),
        machine("ra", "online", ["METAL"], "gpu_utilization_high"),
        machine("van", "online", []),
    ]

    def waits(target, *flags):
        code, job, err = cli("dispatch", "--target", target, "--command", f"echo {target}{flags}", *flags)
        assert code == 0, err
        server.fake.workflow_jobs[("gpu-jobs", job["id"])]["forced_status"] = "ACTIVITY_TASK_STATE_SCHEDULED"
        code, got, err = cli("jobs", "get", "--id", job["id"])
        assert code == 0, err
        return got.get("waiting_on")

    # A busy machine says what holds it; an offline one says it is offline.
    assert "dgx is busy: storage_admission" in waits("dgx")
    assert "evo is offline" in waits("evo")
    # A GPU gate does not hold a CPU job, and a machine without the backend never will.
    assert waits("ra", "--backend", "CPU") is None
    assert "ra is busy: gpu_utilization_high" in waits("ra", "--backend", "METAL")
    assert "van has no CUDA backend" in waits("van", "--backend", "CUDA")
    assert "no linked machine is named nope" in waits("nope")
    # But a CPU job on the machine whose I/O is under pressure waits like any other.
    assert "dgx is busy: storage_admission" in waits("dgx", "--backend", "CPU")

    # The list says it for every scheduled job and leaves finished ones alone.
    code, jobs, err = cli("jobs", "list", "--active")
    assert code == 0, err
    assert any("waiting_on" in j for j in jobs)
    first = jobs[0]["id"]
    server.fake.workflow_jobs[("gpu-jobs", first)]["forced_status"] = "ACTIVITY_TASK_STATE_COMPLETED"
    code, done, err = cli("jobs", "get", "--id", first)
    assert "waiting_on" not in done


def test_jobs_dupes_finds_and_cancels_newer_copies_and_cancel_resolves_run_id(cli, server):
    # Two identical jobs that slipped in before dedup existed (forced distinct ids).
    ids = []
    for _ in range(2):
        code, out, err = cli("dispatch", "--target", "dgx", "--force-new", "--command", "make test")
        assert code == 0, err
        server.fake.workflow_jobs[("gpu-jobs", out["id"])]["forced_status"] = "ACTIVITY_TASK_STATE_SCHEDULED"
        ids.append(out["id"])
    code, other, err = cli("dispatch", "--target", "dgx", "--command", "make lint")
    assert code == 0, err
    server.fake.workflow_jobs[("gpu-jobs", other["id"])]["forced_status"] = "ACTIVITY_TASK_STATE_SCHEDULED"

    code, report, err = cli("jobs", "dupes", "--target", "dgx")
    assert code == 0, err
    assert report["duplicates"] == 1
    assert report["groups"][0]["keep"] == ids[0]
    assert report["groups"][0]["duplicates"] == [ids[1]]
    assert report["canceled"] == []

    code, applied, err = cli("jobs", "dupes", "--target", "dgx", "--apply")
    assert code == 0, err
    assert applied["canceled"] == [ids[1]]
    assert server.fake.workflow_jobs[("gpu-jobs", ids[1])]["forced_status"] == "ACTIVITY_TASK_STATE_CANCELED"
    assert server.fake.workflow_jobs[("gpu-jobs", ids[0])]["forced_status"] == "ACTIVITY_TASK_STATE_SCHEDULED"

    # A schedule-spawned run has a run id distinct from its activity id; cancel resolves it.
    server.fake.workflow_jobs[("gpu-jobs", other["id"])]["runId"] = "sched-run-7"
    code, canceled, err = cli("jobs", "cancel", "--id", other["id"], "--reason", "stale")
    assert code == 0, err
    assert canceled["canceled"] is True
    assert canceled["runId"] == "sched-run-7"
    assert server.fake.workflow_jobs[("gpu-jobs", other["id"])]["forced_status"] == "ACTIVITY_TASK_STATE_CANCELED"


def test_jobs_list_and_cancel_traverse_beyond_10_pages(cli, server):
    # Populate 1,105 historical completed jobs so active jobs sit on page 12 (>10 pages of 100).
    for idx in range(1105):
        jid = f"hist-{idx:04d}"
        server.fake.workflow_jobs[("gpu-jobs", jid)] = {
            "id": jid,
            "activityId": jid,
            "runId": jid,
            "type": "research.bench",
            "taskQueue": "gpu:dgx",
            "input": {"command": f"echo {idx}"},
            "polls": 2,
            "forced_status": "ACTIVITY_TASK_STATE_COMPLETED",
            "startTime": "2026-11-23T00:00:00Z",
        }
    server.fake.workflow_jobs[("gpu-jobs", "zzz-active-late")] = {
        "id": "zzz-active-late",
        "activityId": "zzz-active-late",
        "runId": "late-sched-run-99",
        "type": "research.tick",
        "taskQueue": "gpu:dgx",
        "input": {"command": "echo late"},
        "polls": 0,
        "forced_status": "ACTIVITY_TASK_STATE_SCHEDULED",
        "startTime": "2026-12-19T20:00:00Z",
    }
    code, active, err = cli("jobs", "list", "--active", "--target", "dgx")
    assert code == 0, err
    assert [j["id"] for j in active] == ["zzz-active-late"]
    code2, canceled, err2 = cli("jobs", "cancel", "--id", "zzz-active-late", "--reason", "deep page")
    assert code2 == 0, err2
    assert canceled["runId"] == "late-sched-run-99"
    assert server.fake.workflow_jobs[("gpu-jobs", "zzz-active-late")]["forced_status"] == "ACTIVITY_TASK_STATE_CANCELED"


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


def test_ledger_defaults_to_home_dir_and_supports_limit(cli, monkeypatch, tmp_path):
    from hanzo_research import LocalResearchLedger

    monkeypatch.setenv("HOME", str(tmp_path))
    ledger = LocalResearchLedger(tmp_path / ".hanzo" / "research")
    for i in range(3):
        ledger.record_experiment(_ledger_experiment(i), artifacts={"trace": b'{"ok":true}'})

    code, out, err = cli("ledger")
    assert code == 0, err
    assert len(out) == 3

    code, out, err = cli("ledger", "--limit", "2")
    assert code == 0, err
    assert len(out) == 2

    code, out, err = cli("ledger", "--limit", "0")
    assert code == 0, err
    assert out == []

    code, out, err = cli("query", "--dir", str(tmp_path / ".hanzo" / "research"), "--limit", "1")
    assert code == 0, err
    assert len(out) == 1


def test_bare_jobs_defaults_to_list_and_respects_limit(cli, server):
    for i in range(3):
        code, disp, err = cli("dispatch", "--target", "dgx", "--command", f"echo job-{i}")
        assert code == 0, err
        server.fake.workflow_jobs[("gpu-jobs", disp["id"])]["forced_status"] = "ACTIVITY_TASK_STATE_SCHEDULED"

    code, out, err = cli("jobs")
    assert code == 0, err
    assert len(out) == 3

    code, out, err = cli("jobs", "--active", "--target", "dgx")
    assert code == 0, err
    assert len(out) == 3

    code, out, err = cli("jobs", "--limit", "2")
    assert code == 0, err
    assert len(out) == 2

    code, out, err = cli("jobs", "list", "--limit", "1")
    assert code == 0, err
    assert len(out) == 1

    code, out, err = cli("jobs", "--limit", "0")
    assert code == 0, err
    assert out == []


def test_list_query_limit_and_studies_runs_status_shorthands(cli, server, tmp_path):
    from hanzo_research import Research

    plan_doc = {
        "benchmarks": [{"id": f"bench-{i}", "metric": "accuracy"} for i in range(3)],
        "studies": [{"id": f"study-{i}", "title": f"Study {i}"} for i in range(3)],
        "runs": [{**run(i), "study": f"study-{i}"} for i in range(3)],
    }
    f = tmp_path / "plan.json"
    f.write_text(json.dumps(plan_doc))
    code, _, err = cli("post", str(f))
    assert code == 0, err

    client = Research(base=server.url, api_key=HANZO, repo=".")
    client.ingest(
        experiments=[
            {"id": f"cloud-exp-{i}", "kind": "bench", "subject": "hanzoai/python-sdk", "meta": {"verdict": "proven"}}
            for i in range(3)
        ]
    )

    code, out, err = cli("list", "runs", "--limit", "2")
    assert code == 0, err
    assert len(out["data"]) == 2 and out["total"] == 3

    code, out, err = cli("list", "studies", "--limit", "2")
    assert code == 0, err
    assert len(out) == 2

    code, out, err = cli("list", "benchmarks", "--limit", "1")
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

    code, out, err = cli("studies", "--scope", "nonexistent")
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

    code, job, err = cli("dispatch", "--target", "dgx", "--command", "echo status-check")
    assert code == 0, err
    server.fake.workflow_jobs[("gpu-jobs", job["id"])]["forced_status"] = "ACTIVITY_TASK_STATE_SCHEDULED"

    code, out, err = cli("status", "demo-dev-c-s0")
    assert code == 0, err
    assert out["kind"] == "run" and out["id"] == "demo-dev-c-s0" and out["completion"] == "complete"

    code, out, err = cli("status", "study-1")
    assert code == 0, err
    assert out["kind"] == "study" and out["id"] == "study-1"

    code, out, err = cli("status", job["id"])
    assert code == 0, err
    assert out["kind"] == "job" and out["id"] == job["id"]

    code, out, err = cli("status", "missing-id-xyz")
    assert code == 1 and "no run, study, or job" in err


def test_ledger_honors_hanzo_research_dir_env_and_rejects_negative_limit(cli, monkeypatch, tmp_path):
    from hanzo_research import LocalResearchLedger

    env_dir = tmp_path / "custom-research-dir"
    ledger = LocalResearchLedger(env_dir)
    for i in range(3):
        ledger.record_experiment(_ledger_experiment(i), artifacts={"trace": b'{"ok":true}'})
    monkeypatch.setenv("HANZO_RESEARCH_DIR", str(env_dir))

    code, out, err = cli("ledger")
    assert code == 0, err
    assert len(out) == 3

    code, out, err = cli("ledger", "--limit", "1")
    assert code == 0, err
    assert len(out) == 1

    code, _, err = cli("ledger", "--limit", "-1")
    assert code == 2 and "non-negative" in err


def test_singular_aliases_limit_forwarding_and_status_distinct_run_id(cli, server, tmp_path):
    from hanzo_research import Research

    plan_doc = {
        "studies": [{"id": f"study-{i}", "title": f"Study {i}"} for i in range(3)],
        "runs": [{**run(i), "study": f"study-{i}"} for i in range(3)],
    }
    f = tmp_path / "plan.json"
    f.write_text(json.dumps(plan_doc))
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

    # Singular aliases: `study`, `run`, `machine`, `job`.
    code, s_sing, err = cli("study", "--id", "study-1")
    assert code == 0, err
    assert [s["id"] for s in s_sing] == ["study-1"]

    code, r_sing, err = cli("run", "--id", "demo-dev-c-s1")
    assert code == 0, err
    assert [r["id"] for r in r_sing["data"]] == ["demo-dev-c-s1"]

    server.fake.fleet_workers[:] = [
        {"id": "dgx", "hostname": "dgx", "status": "online", "backends": ["CUDA"], "busy": True, "busy_reason": "gpu_busy"},
    ]
    code, m_plural, err = cli("machines")
    assert code == 0, err
    code, m_sing, err = cli("machine")
    assert code == 0, err
    assert m_sing == m_plural and [m["id"] for m in m_sing] == ["dgx"]

    for i in range(3):
        c, d, e = cli("dispatch", "--target", "dgx", "--command", f"echo alias-{i}")
        assert c == 0, e
        server.fake.workflow_jobs[("gpu-jobs", d["id"])]["forced_status"] = "ACTIVITY_TASK_STATE_SCHEDULED"

    code, j_sing, err = cli("job", "--active", "--limit", "2")
    assert code == 0, err
    assert len(j_sing) == 2

    # `status` resolves workflow jobs whose `runId` differs from `activityId` and annotates `waiting_on`.
    server.fake.workflow_jobs[("gpu-jobs", "sched-act-9")] = {
        "id": "sched-act-9",
        "activityId": "sched-act-9",
        "runId": "sched-run-999",
        "type": "research.tick",
        "taskQueue": "gpu:dgx",
        "input": {"command": "echo tick"},
        "polls": 0,
        "forced_status": "ACTIVITY_TASK_STATE_SCHEDULED",
        "startTime": "2026-12-20T00:00:00Z",
    }
    code, st_sched, err = cli("status", "sched-act-9")
    assert code == 0, err
    assert st_sched["kind"] == "job"
    assert st_sched["id"] == "sched-act-9"
    assert st_sched["runId"] == "sched-run-999"
    assert "dgx is busy" in st_sched.get("waiting_on", "")


def test_list_shorthands_limit_rows_without_changing_totals(cli, server, tmp_path):
    f = tmp_path / "plan.json"
    f.write_text(json.dumps({"runs": [run(1), run(2)], "studies": [{"id": "a"}, {"id": "b"}]}))
    assert cli("post", str(f))[0] == 0
    for kind in ("runs", "studies"):
        code, page, err = cli(kind, "--limit", "1", "--json")
        assert code == 0, err
        assert page == cli("-o", "json", "list", kind, "--limit", "1")[1]
        assert len(page if kind == "studies" else page["data"]) == 1
        query = server.fake.requests[-1]["query"]
        if kind == "studies":
            assert query["limit"] == "1"
        if kind == "runs":
            assert page["total"] == 2
            assert query["limit"] == "1"
            assert page["completion"]["complete"] == 2


def test_jobs_defaults_to_list_and_status_checks_run_study_then_job(cli, server, tmp_path):
    f = tmp_path / "plan.json"
    f.write_text(json.dumps({"runs": [run(1)], "studies": [{"id": "s"}]}))
    assert cli("post", str(f))[0] == 0
    for jid in ("j1", "j2"):
        server.fake.workflow_jobs[("gpu-jobs", jid)] = {
            "id": jid, "runId": jid, "type": "research.bench", "taskQueue": "gpu:dgx", "input": {}, "polls": 2,
        }
    code, jobs, err = cli("jobs", "--limit", "1", "-o", "json")
    assert code == 0, err
    assert len(jobs) == 1 and jobs == cli("jobs", "list", "--limit", "1")[1]

    paths = ["/v1/research/runs", "/v1/research/studies", "/v1/workflow/namespaces/gpu-jobs/activities/j1/j1"]
    for n, record_id in enumerate(("demo-dev-c-s1", "s", "j1"), start=1):
        before = len(server.fake.requests)
        code, item, err = cli("--json", "status", record_id)
        assert code == 0, err
        assert item["id"] == record_id
        assert item["kind"] == ("run", "study", "job")[n - 1]
        assert [r["path"] for r in server.fake.requests[before:]] == paths[:n]


def test_status_never_treats_errors_or_mismatches_as_misses(cli, monkeypatch):
    from hanzo_research.errors import Denied, Missing
    from hanzo_research.transport import Transport

    for reply in (
        Denied("forbidden", 403), {}, {"data": [{"id": "wrong"}]}, {"data": None},
        {"data": [], "total": 2}, {"data": [], "next": "more"}, {"data": [], "truncated": True},
        {"data": [], "ok": False}, {"data": [], "error": "denied"},
    ):
        paths = []

        def get(self, path, query=None, auth=True):
            paths.append(path)
            if isinstance(reply, Denied):
                raise reply
            return reply

        monkeypatch.setattr(Transport, "get", get)
        assert cli("status", "test")[0] == 1
        assert paths == ["/v1/research/runs"]

    def lookup(self, path, query=None, auth=True):
        if path == "/v1/research/runs":
            raise Missing("missing", 404)
        if path == "/v1/research/studies":
            return {"data": None, "total": 0}
        assert path == "/v1/workflow/namespaces/gpu-jobs/activities/test/sched-1"
        return {"execution": {"workflowId": "test", "runId": "sched-1"}, "state": "ACTIVITY_TASK_STATE_COMPLETED"}

    monkeypatch.setattr(Transport, "get", lookup)
    assert cli("status", "test", "--run-id", "sched-1")[1]["execution"]["workflowId"] == "test"


def test_scheduled_status_resolves_execution_only_after_missing(cli, monkeypatch):
    from hanzo_research.errors import Missing
    from hanzo_research.transport import Transport

    base = "/v1/workflow/namespaces/gpu-jobs/activities"
    routes = []

    def get(self, path, query=None, auth=True):
        if path.startswith("/v1/research/"):
            return {"data": []}
        routes.append(path)
        if path == f"{base}/job/job":
            raise Missing("missing", 404)
        if path.startswith(f"{base}?"):
            return {"activities": [{"execution": {"workflowId": "job", "runId": "scheduled"}}]}
        return {"activityId": "job", "runId": "scheduled", "state": "ACTIVITY_TASK_STATE_STARTED"}

    monkeypatch.setattr(Transport, "get", get)
    assert cli("status", "job")[1]["runId"] == "scheduled"
    assert routes == [f"{base}/job/job", f"{base}?pageSize=100", f"{base}/job/scheduled"]


@pytest.mark.parametrize("job", [{}, {"id": "other"}, {"activityId": "test", "ok": False}, {"id": "test", "error": "x"}])
def test_status_rejects_missing_mismatched_and_failed_job_identity(cli, monkeypatch, job):
    from hanzo_research.transport import Transport

    def get(self, path, query=None, auth=True):
        if path.startswith("/v1/research/"):
            assert query["project"] is None
            return {"data": []}
        return dict(job, state="ACTIVITY_TASK_STATE_STARTED")

    monkeypatch.setattr(Transport, "get", get)
    assert cli("status", "test")[0] == 1


def test_correlate_and_dispatch_cancel_use_separate_science_routes(cli, monkeypatch):
    from hanzo_research.transport import Transport

    calls = []

    def read(self, path, query=None, auth=True):
        assert auth and path == "/v1/research/correlate"
        assert query == {"agent_model": "zen", "project": "research"}
        return {"rankings": [1, 2], "total": 2}

    def write(self, path, body):
        calls.append(path)
        return {"id": "disp-1"}

    monkeypatch.setattr(Transport, "get", read)
    monkeypatch.setattr(Transport, "post", write)
    assert cli("--project", "research", "correlate", "--agent-model", "zen", "--limit", "1")[1] == {
        "rankings": [1], "total": 2,
    }
    assert cli("cancel", "../x")[0] == 2
    assert cli("cancel", "disp-1", "--json")[1] == {"id": "disp-1"}
    assert calls == ["/v1/research/dispatch/disp-1/cancel"]
