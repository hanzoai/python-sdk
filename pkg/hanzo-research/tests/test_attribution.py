from __future__ import annotations

import json

import pytest

from conftest import HANZO
from hanzo_research import Research, attribution
from hanzo_research.protocol import (
    CorrectnessChecks,
    ExperimentRecordV2,
    HardwareSpec,
    LocalResearchLedger,
    StatisticalComparison,
    WorkloadManifest,
)


def who(env=None, parents=()):
    return attribution.resolve(env or {}, lambda: list(parents))


@pytest.mark.parametrize(
    "name,harness",
    [
        ("claude", "claude-code"),
        ("/Users/a/.local/bin/agy", "antigravity"),
        ("antigravity-client", "antigravity"),
        ("codex-linux-sandbox", "codex"),
        ("gemini-cli-mcp-client", "gemini"),
        ("hanzo-dev", "hanzo-dev"),
        ("zsh", ""),
        ("hanzo", ""),
    ],
)
def test_the_harness_is_read_from_the_name(name, harness):
    assert attribution.harness_of(name) == harness


def test_env_wins_then_claudecode_then_the_nearest_known_ancestor():
    assert who({"HANZO_AGENT_HARNESS": "codex", "CLAUDECODE": "1"}, ["agy"]).harness == "codex"
    assert who({"CLAUDECODE": "1"}, ["agy"]).harness == "claude-code"
    assert who(parents=["zsh", "python3", "agy", "claude"]).harness == "antigravity"
    assert who(parents=["zsh", "init"]).harness == "unknown"


def test_machine_model_and_client_are_declared_or_derived():
    a = who({"HANZO_MACHINE": "isis", "HANZO_AGENT_MODEL": "zen7", "HANZO_MCP_CLIENT": "antigravity-client@v1.0.0"})
    assert (a.machine, a.model, a.client) == ("isis", "zen7", "antigravity-client@v1.0.0")
    b = who()
    assert b.machine and b.model == "unknown" and b.client.startswith("hanzo-research@")


def test_scientist_and_by_are_the_one_shape_the_ledger_reads():
    a = who({"HANZO_AGENT_HARNESS": "antigravity", "HANZO_MACHINE": "ra"})
    assert a.scientist() == {
        "agent_id": "antigravity", "harness": "antigravity", "model": "unknown", "protocol": "agent-attribution-v1",
    }
    by = json.loads(a.by())
    assert by["schema"] == "scientist/v1" and by["protocol"] == "agent-attribution-v1"
    assert (by["agent_id"], by["harness"], by["worker"], by["source"]) == ("antigravity", "antigravity", "ra", "derived")
    assert "proposer" not in by


def test_stamp_fills_gaps_and_never_overwrites():
    a = who({"HANZO_AGENT_HARNESS": "codex", "HANZO_AGENT_MODEL": "gpt", "HANZO_MACHINE": "evo"})
    row = {"agent_harness": "claude-code", "meta": {}}
    a.stamp(row)
    assert row["agent_harness"] == "claude-code"
    assert (row["agent_model"], row["meta"]["machine"]) == ("gpt", "evo")
    assert row["mcp_client"].startswith("hanzo-research@")
    row2 = {"meta": {"machine": "isis"}}
    a.stamp(row2)
    assert row2["meta"]["machine"] == "isis"


def test_a_job_carries_who_sent_it_and_the_caller_can_override(server, monkeypatch):
    monkeypatch.setenv("HANZO_AGENT_HARNESS", "antigravity")
    monkeypatch.setenv("HANZO_MACHINE", "dgx")
    client = Research(base=server.url, api_key=HANZO)
    job = client.dispatch_task({"command": "true"}, target="dgx", job_id="attr-1")
    assert job["input"]["scientist"]["harness"] == "antigravity"
    assert set(job["input"]["scientist"]) == {"agent_id", "harness", "model", "protocol"}
    own = {"agent_id": "kai", "schema": "scientist/v1"}
    job2 = client.dispatch_task({"command": "true", "scientist": own}, target="dgx", job_id="attr-2")
    assert job2["input"]["scientist"] == own


def test_attribution_does_not_split_duplicates(server, monkeypatch):
    client = Research(base=server.url, api_key=HANZO)
    monkeypatch.setenv("HANZO_AGENT_HARNESS", "codex")
    first = client.dispatch_task({"command": "same"}, target="dgx", idempotency_key="k")
    monkeypatch.setenv("HANZO_AGENT_HARNESS", "claude-code")
    second = client.dispatch_task({"command": "same"}, target="dgx", idempotency_key="k")
    assert first["input"]["_dedup_key"] == second["input"]["_dedup_key"]


def record(**extra) -> ExperimentRecordV2:
    return ExperimentRecordV2(
        project="default",
        study="attr-study",
        objective="attribution reaches the ledger",
        hypothesis="a synced record names its agent and machine",
        experiment_id="attr:exp:1",
        repo="hanzoai/research",
        commit="0" * 40,
        hardware=HardwareSpec(host="dgx", architecture="aarch64", backend="CPU"),
        workload_manifest=WorkloadManifest(manifest_id="wl", dataset="synthetic"),
        baseline={"mean": 1.0},
        candidate={"mean": 2.0},
        statistical_comparison=StatisticalComparison(metric="m", n=2, baseline_mean=1.0, candidate_mean=2.0, verdict="win"),
        correctness=CorrectnessChecks(parity_passed=True, memory_integrity_passed=True),
        raw_samples={"baseline": [1.0, 1.0], "candidate": [2.0, 2.0]},
        conclusion="ok",
        **extra,
    )


def test_a_record_dump_is_unchanged_without_an_agent_and_carries_it_with_one():
    assert "agent" not in record().dump()
    r = record(agent={"harness": "codex", "model": "m", "client": "c", "machine": "ra"})
    assert r.dump()["agent"]["machine"] == "ra"
    assert ExperimentRecordV2.load(r.dump()).agent == r.agent


def test_the_wire_names_the_recording_agent_and_leaves_an_old_record_unknown():
    wire = record(agent={"harness": "codex", "model": "m", "client": "c", "machine": "ra"}).to_experiment_wire()
    assert (wire["agent_harness"], wire["agent_model"], wire["mcp_client"]) == ("codex", "m", "c")
    assert wire["meta"]["machine"] == "ra"
    old = record().to_experiment_wire()
    assert (old["agent_harness"], old["meta"]["machine"]) == ("unknown", "dgx")


def test_sync_files_the_record_with_its_own_attribution_not_the_syncing_process(server, tmp_path, monkeypatch):
    monkeypatch.setenv("HANZO_AGENT_HARNESS", "claude-code")
    client = Research(base=server.url, api_key=HANZO, repo=str(tmp_path))
    ledger = LocalResearchLedger.open(tmp_path / "ledger", run_id="attr-sync")
    ledger.record_experiment(record(agent={"harness": "antigravity", "model": "m", "client": "c", "machine": "isis"}),
                             artifacts={"raw": b"x\n"})
    old = record()
    old.experiment_id = "attr:exp:old"
    ledger.record_experiment(old, artifacts={"raw": b"y\n"})
    assert all(rc.readback_verified for rc in ledger.sync_to_cloud(client))
    filed = {e["id"]: e for e in server.fake.experiments["hanzo"]}
    assert filed["attr:exp:1"]["agent_harness"] == "antigravity"
    assert filed["attr:exp:1"]["meta"]["machine"] == "isis"
    assert filed["attr:exp:old"]["agent_harness"] == "unknown"
    assert filed["attr:exp:old"]["meta"]["machine"] == "dgx"
