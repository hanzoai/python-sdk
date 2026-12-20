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


def _make_ledger_record(exp_id: str, study: str = "parity-study"):
    from hanzo_research import (
        CorrectnessChecks,
        ExperimentRecordV2,
        HardwareSpec,
        StatisticalComparison,
        WorkloadManifest,
    )

    return ExperimentRecordV2(
        project="default",
        study=study,
        objective="Check CLI parity",
        hypothesis="Candidate improves metric",
        experiment_id=exp_id,
        repo="hanzoai/ml",
        commit="a" * 40,
        branch="main",
        artifact_hashes={"weights": "b" * 64},
        hardware=HardwareSpec(host="dgx", backend="CUDA", gpu="NVIDIA GB10"),
        workload_manifest=WorkloadManifest(manifest_id="m1", manifest_sha256="c" * 64),
        baseline={"name": "base", "mean_us": 100.0, "n": 3},
        candidate={"name": "cand", "mean_us": 80.0, "n": 3},
        statistical_comparison=StatisticalComparison(
            metric="latency",
            unit="us",
            higher_is_better=False,
            n=3,
            baseline_mean=100.0,
            candidate_mean=80.0,
            verdict="win",
        ),
        correctness=CorrectnessChecks(parity_passed=True),
        raw_samples={"baseline": [100.0, 101.0, 99.0], "candidate": [80.0, 81.0, 79.0]},
        conclusion="faster",
    )


def test_ledger_defaults_to_home_dir_and_supports_limit_and_json(cli, monkeypatch, tmp_path):
    from hanzo_research import LocalResearchLedger

    monkeypatch.setenv("HOME", str(tmp_path))
    default_dir = tmp_path / ".hanzo" / "research"
    ledger = LocalResearchLedger(default_dir)
    for i in range(4):
        ledger.record_experiment(_make_ledger_record(f"exp-{i}"))

    # Zero-argument `ledger` uses ~/.hanzo/research.
    code, rows, err = cli("ledger")
    assert code == 0, err
    assert len(rows) == 4

    # `--limit` and `--json` work cleanly.
    code, limited, err = cli("ledger", "--limit", "2", "--json")
    assert code == 0, err
    assert len(limited) == 2

    code, zero, err = cli("ledger", "--limit", "0")
    assert code == 0, err
    assert zero == []

    code, _, err = cli("ledger", "--limit", "-1")
    assert code == 2 and "--limit" in err

    # Local `query --dir ... --limit N` also caps results.
    code, q_rows, err = cli("query", "--dir", str(default_dir), "--limit", "2", "--json")
    assert code == 0, err
    assert len(q_rows) == 2


def test_jobs_defaults_to_list_supports_limit_json_and_positional_id(cli, server):
    server.fake.fleet_workers[:] = [
        {"id": "dgx", "hostname": "dgx", "status": "online", "backends": ["CUDA"], "busy": True, "busy_reason": "gpu_busy"},
    ]
    jids = []
    for i in range(4):
        code, out, err = cli("dispatch", "--target", "dgx", "--command", f"echo job-{i}")
        assert code == 0, err
        server.fake.workflow_jobs[("gpu-jobs", out["id"])]["forced_status"] = "ACTIVITY_TASK_STATE_SCHEDULED"
        jids.append(out["id"])

    # Default action is `list`, preserving wait-reason annotation.
    code, jobs_all, err = cli("jobs")
    assert code == 0, err
    assert len(jobs_all) == 4
    assert all("dgx is busy: gpu_busy" in j.get("waiting_on", "") for j in jobs_all)

    # `jobs --limit N` and `jobs --json --limit N` work directly as `jobs list`.
    code, jobs_lim, err = cli("jobs", "--limit", "2", "--json")
    assert code == 0, err
    assert len(jobs_lim) == 2

    code, jobs_explicit, err = cli("jobs", "list", "--limit", "2")
    assert code == 0, err
    assert [j["id"] for j in jobs_lim] == [j["id"] for j in jobs_explicit]

    # Positional `<id>` works for `jobs get` (with wait-reason) and `jobs cancel`.
    code, got, err = cli("jobs", "get", jids[0])
    assert code == 0, err
    assert got["id"] == jids[0]
    assert "dgx is busy: gpu_busy" in got.get("waiting_on", "")

    code, canceled, err = cli("jobs", "cancel", jids[0], "--reason", "positional cancel")
    assert code == 0, err
    assert canceled["canceled"] is True
    assert server.fake.workflow_jobs[("gpu-jobs", jids[0])]["forced_status"] == "ACTIVITY_TASK_STATE_CANCELED"


def test_list_query_studies_runs_limit_and_shorthands(cli, server, tmp_path):
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(
        json.dumps(
            {
                "studies": [{"id": f"study-{i}", "title": f"Study {i}"} for i in range(5)],
                "runs": [run(i) for i in range(5)],
            }
        )
    )
    code, _, err = cli("post", str(plan_file))
    assert code == 0, err

    # Seed cloud experiments for cloud `query --limit`.
    server.fake.experiments["hanzo"] = [
        {"id": f"exp:{i}", "kind": "bench", "subject": "hanzoai/ml/CUDA", "task": "s1", "project": "default", "meta": {"study": "s1", "verdict": "proven"}}
        for i in range(5)
    ]

    # `list studies --limit 3` and shorthand `studies --limit 3 --json`.
    code, list_studies, err = cli("list", "studies", "--limit", "3")
    assert code == 0, err
    assert len(list_studies) == 3

    code, short_studies, err = cli("studies", "--limit", "3", "--json")
    assert code == 0, err
    assert short_studies == list_studies

    # `list runs --limit 3` and shorthand `runs --limit 3 --json`.
    code, list_runs, err = cli("list", "runs", "--limit", "3")
    assert code == 0, err
    assert len(list_runs["data"]) == 3
    assert list_runs["total"] == 5

    code, short_runs, err = cli("runs", "--limit", "3", "--json")
    assert code == 0, err
    assert short_runs == list_runs

    # Cloud `query --limit 3`.
    code, q_cloud, err = cli("query", "--study", "s1", "--limit", "3", "--json")
    assert code == 0, err
    assert len(q_cloud) == 3


def test_status_resolves_run_then_study_then_job(cli, server, tmp_path):
    server.fake.fleet_workers[:] = [
        {"id": "dgx", "hostname": "dgx", "status": "online", "backends": ["CUDA"], "busy": True, "busy_reason": "busy_io"},
    ]
    plan_file = tmp_path / "entities.json"
    shared_run_study_id = "shared-run-wins"
    shared_study_job_id = "shared-study-wins"
    plan_file.write_text(
        json.dumps(
            {
                "studies": [
                    {"id": shared_run_study_id, "title": "Shadowed by run"},
                    {"id": shared_study_job_id, "title": "Shadows job", "finding": "proven"},
                ],
                "runs": [
                    {**run(1), "id": shared_run_study_id},
                ],
            }
        )
    )
    code, _, err = cli("post", str(plan_file))
    assert code == 0, err

    # Create jobs including one sharing an ID with `shared_study_job_id` and one job-only ID.
    for jid in (shared_study_job_id, "job-only-42"):
        server.fake.workflow_jobs[("gpu-jobs", jid)] = {
            "id": jid,
            "activityId": jid,
            "runId": jid,
            "type": "research.bench",
            "taskQueue": "gpu:dgx",
            "input": {"command": "echo hi"},
            "polls": 0,
            "forced_status": "ACTIVITY_TASK_STATE_SCHEDULED",
            "startTime": "2026-12-19T00:00:00Z",
        }

    # 1. Run wins over study when both share an ID.
    code, out, err = cli("status", shared_run_study_id, "--json")
    assert code == 0, err
    assert out["kind"] == "run"
    assert out["id"] == shared_run_study_id
    assert out["status"] == "complete"
    assert out["data"]["id"] == shared_run_study_id

    # 2. Study wins over job when no run exists for the ID.
    code, out, err = cli("status", shared_study_job_id, "--json")
    assert code == 0, err
    assert out["kind"] == "study"
    assert out["id"] == shared_study_job_id
    assert out["status"] == "concluded"
    assert out["data"]["id"] == shared_study_job_id

    # 3. Job fallback resolves when neither run nor study exists, including wait-reason.
    code, out, err = cli("status", "job-only-42", "--json")
    assert code == 0, err
    assert out["kind"] == "job"
    assert out["id"] == "job-only-42"
    assert out["status"] == "ACTIVITY_TASK_STATE_SCHEDULED"
    assert "dgx is busy: busy_io" in out["data"].get("waiting_on", "")

    # 4. Missing everywhere returns exit code 1 with clear error.
    code, out, err = cli("status", "nonexistent-id-999")
    assert code == 1
    assert out is None
    assert "no run, study, or job found" in err

    # 5. Auth error is not swallowed as 404.
    code, out, err = cli("--org", "zoo", "status", "job-only-42")
    assert code == 1
    assert "cannot act in org zoo" in err
