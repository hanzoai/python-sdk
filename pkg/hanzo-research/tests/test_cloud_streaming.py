"""Tests proving cloud write-through streaming is the default across WAL, ledger, controller, and CLI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import HANZO
from hanzo_research import (
    CorrectnessChecks,
    ExperimentRecordV2,
    HardwareSpec,
    LocalResearchLedger,
    Research,
    ResearchWal,
    StatisticalComparison,
    WorkloadManifest,
)
from hanzo_research.cli import main as cli_main
from hanzo_research.errors import Denied, Invalid


def _exp(exp_id: str, *, study: str = "cloud-stream-study") -> ExperimentRecordV2:
    return ExperimentRecordV2(
        project="default",
        study=study,
        objective="Verify immediate cloud write-through streaming",
        hypothesis="Streaming directly to /v1/research leaves zero pending_sync receipts",
        experiment_id=exp_id,
        repo="hanzoai/python-sdk",
        commit="deadbeef1234",
        artifact_hashes={"trace": "a" * 64},
        hardware=HardwareSpec(host="dgx", backend="CUDA"),
        workload_manifest=WorkloadManifest(manifest_id=f"m-{exp_id}", dataset="demo"),
        baseline={"mean": 1.0, "n": 3},
        candidate={"mean": 1.4, "n": 3},
        statistical_comparison=StatisticalComparison(
            metric="speedup",
            n=3,
            baseline_mean=1.0,
            candidate_mean=1.4,
            delta=0.4,
            ratio=1.4,
            verdict="proven",
        ),
        correctness=CorrectnessChecks(parity_passed=True, safety_passed=True, memory_integrity_passed=True),
        raw_samples={"baseline": [1.0, 1.0, 1.0], "candidate": [1.4, 1.4, 1.4]},
        conclusion="Cloud write-through verified",
    )


def test_ledger_record_streams_immediately_to_cloud_by_default(server, monkeypatch, tmp_path):
    monkeypatch.setenv("HANZO_API_KEY", HANZO)
    monkeypatch.setenv("RESEARCH_BASE", server.url)

    ledger = LocalResearchLedger(tmp_path / "ledger")
    res = ledger.record_experiment(_exp("stream-1"), artifacts={"trace": b'{"ok":true}'})

    assert res["cloud_synced"] is True
    assert res["receipt"]["status"] == "synced_verified"
    assert res["receipt"]["readback_verified"] is True
    assert not ledger.has_pending_buffer()

    client = Research(base=server.url, api_key=HANZO, repo=".")
    assert any(s.id == "cloud-stream-study" for s in client.studies(id="cloud-stream-study"))
    assert any(e.id == "stream-1" for e in client.query())
    assert len(client.evidence_versions("wal://hanzo-shared/1")) == 1


def test_wal_append_streams_through_and_buffers_only_when_offline(server, monkeypatch, tmp_path):
    monkeypatch.setenv("HANZO_API_KEY", HANZO)
    monkeypatch.setenv("RESEARCH_BASE", server.url)

    w = ResearchWal.open(str(tmp_path / "wal"), "run-stream")
    ev1 = w.append("step", {"i": 1})
    assert w.last_spool_report is not None
    assert not w.last_spool_report.offline and w.last_spool_report.drained == 1

    client = Research(base=server.url, api_key=HANZO, repo=".")
    assert len(client.evidence_versions("wal://run-stream/1")) == 1

    # Simulate cloud outage (503): event buffers durably in WAL without failing the caller.
    server.fake.unavailable = 5
    ev2 = w.append("step", {"i": 2})
    assert ev2.sequence == 2
    assert w.last_spool_report.offline is True
    assert w.last_spool_report.pending == 1
    assert client.evidence_versions("wal://run-stream/2") == []

    # Next online append auto-drains the buffered event + new event cleanly.
    server.fake.unavailable = 0
    ev3 = w.append("step", {"i": 3})
    assert ev3.sequence == 3
    assert w.last_spool_report.offline is False
    assert w.last_spool_report.drained == 2
    assert len(client.evidence_versions("wal://run-stream/2")) == 1
    assert len(client.evidence_versions("wal://run-stream/3")) == 1
    assert ev1.sequence == 1


def test_offline_ledger_buffer_auto_drains_on_cli_post(server, monkeypatch, tmp_path, capsys):
    home_ledger = tmp_path / ".hanzo" / "research"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HANZO_API_KEY", HANZO)
    monkeypatch.setenv("RESEARCH_BASE", server.url)

    # Record while cloud is down -> buffered as pending_sync.
    server.fake.unavailable = 10
    ledger = LocalResearchLedger(home_ledger)
    res = ledger.record_experiment(_exp("offline-1"), artifacts={"trace": b'{"buffered":true}'})
    assert res["cloud_synced"] is False
    assert res["receipt"]["status"] == "pending_sync"
    assert ledger.has_pending_buffer() is True

    # Cloud recovers -> `hanzo-research post` writes to cloud AND auto-drains the offline buffer.
    server.fake.unavailable = 0
    plan_file = tmp_path / "plan.json"
    plan_file.write_text(json.dumps({"studies": [{"id": "post-study", "title": "Post"}]}), encoding="utf-8")
    code = cli_main(["--base", server.url, "post", str(plan_file)])
    assert code == 0
    _ = json.loads(capsys.readouterr().out)

    assert ledger.has_pending_buffer() is False
    receipts = ledger.receipts()
    assert len(receipts) == 1 and receipts[0].status == "synced_verified" and receipts[0].readback_verified


def test_cli_ledger_and_query_default_to_cloud_and_allow_explicit_local(server, monkeypatch, tmp_path, capsys):
    home_ledger = tmp_path / ".hanzo" / "research"
    monkeypatch.setenv("HOME", str(tmp_path))
    # Create one offline local entry while unauthenticated.
    LocalResearchLedger(home_ledger, cloud_stream=False).record_experiment(
        _exp("local-only-1"), artifacts={"trace": b'{"local":true}'}
    )

    monkeypatch.setenv("HANZO_API_KEY", HANZO)
    monkeypatch.setenv("RESEARCH_BASE", server.url)

    # Default `ledger` and `query` read cloud (empty), NOT the local buffer.
    assert cli_main(["--base", server.url, "ledger"]) == 0
    cloud_ledger = json.loads(capsys.readouterr().out)
    assert cloud_ledger == {"data": [], "total": 0}

    assert cli_main(["--base", server.url, "query"]) == 0
    cloud_query = json.loads(capsys.readouterr().out)
    assert cloud_query == []

    # Explicit `--local` reads the local buffer.
    assert cli_main(["ledger", "--local"]) == 0
    local_ledger = json.loads(capsys.readouterr().out)
    assert local_ledger["local"] is True and local_ledger["total"] == 1

    assert cli_main(["query", "--local"]) == 0
    local_query = json.loads(capsys.readouterr().out)
    assert len(local_query) == 1 and local_query[0]["experiment_id"] == "local-only-1"


def test_server_validation_and_auth_errors_never_silently_buffer(tmp_path):
    class _RejectingClient:
        def __init__(self, exc: Exception) -> None:
            self.exc = exc

        def evidence(self, record: Any, *, idempotency_key: str | None = None) -> Any:
            raise self.exc

        def record(self, benchmarks=(), studies=(), papers=()):
            raise self.exc

    w = ResearchWal.open(str(tmp_path / "wal-val"), "run-val", client=_RejectingClient(Invalid("bad schema", 422)))
    with pytest.raises(Invalid, match="bad schema"):
        w.append("step", {"i": 1})

    ledger = LocalResearchLedger(tmp_path / "ledger-auth", client=_RejectingClient(Denied("forbidden", 403)))
    with pytest.raises(Denied, match="forbidden"):
        ledger.record_experiment(_exp("auth-fail-1"), artifacts={"trace": b'{"x":1}'})


def test_sync_plane_422_never_blocks_other_planes_artifacts_and_marks_partial_sync(server, tmp_path):
    """A 422 server-gate error never blocks studies/experiments/artifacts and truthfully marks partial_sync."""
    ledger = LocalResearchLedger(tmp_path / "ledger-422", cloud_stream=False)
    ledger.record_experiment(_exp("gate-422-1"), artifacts={"trace": b'{"metric":1.4}'})

    real_client = Research(base=server.url, api_key=HANZO, repo=".")
    uploaded_count = 0
    real_upload = real_client.upload_artifact

    def _counting_upload(*args: Any, **kwargs: Any) -> Any:
        nonlocal uploaded_count
        uploaded_count += 1
        return real_upload(*args, **kwargs)

    class _RunsGate422Client:
        """Wraps real Research client while simulating a 422 rejection on the record plane."""

        def __init__(self, inner: Research) -> None:
            self._inner = inner
            self.http = inner.http
            self.record_calls = 0

        def record(self, benchmarks=(), studies=(), papers=()):
            self.record_calls += 1
            # Benchmarks & studies still persist via inner, then simulate a 422 runs gate error.
            self._inner.record(benchmarks=benchmarks, studies=studies, papers=papers)
            raise Invalid(
                'POST /v1/research/runs: 422: run "gate-422-1" sets questions, answered, when, ended, measures: '
                "a number, a count and a time are made by the server and filed only by the eval service (POST /v1/eval/runs)",
                422,
                "POST",
                "/v1/research/runs",
            )

        def ingest(self, **kwargs: Any) -> Any:
            return self._inner.ingest(**kwargs)

        def upload_artifact(self, *args: Any, **kwargs: Any) -> Any:
            return _counting_upload(*args, **kwargs)

        def get_artifact(self, sha: str) -> bytes:
            return self._inner.get_artifact(sha)

        def studies(self, **kwargs: Any) -> Any:
            return self._inner.studies(**kwargs)

        def query(self, **kwargs: Any) -> Any:
            return self._inner.query(**kwargs)

        def evidence(self, *args: Any, **kwargs: Any) -> Any:
            return self._inner.evidence(*args, **kwargs)

    gated = _RunsGate422Client(real_client)
    receipts = ledger.sync_to_cloud(gated)
    assert len(receipts) == 1
    rc = receipts[0]
    # Truthful partial_sync: never fabricates readback_verified=True when a 422 gate occurred.
    assert rc.status == "partial_sync"
    assert rc.readback_verified is False
    assert "422" in rc.error and "/v1/eval/runs" in rc.error
    # Benchmarks, studies, experiments, SHA-256 artifacts, and WAL evidence all synced cleanly!
    assert "trace" in rc.uploaded_artifacts and "record" in rc.uploaded_artifacts
    assert any(s.id == "cloud-stream-study" for s in real_client.studies(id="cloud-stream-study"))
    assert any(e.id == "gate-422-1" for e in real_client.query())
    assert len(real_client.evidence_versions("wal://hanzo-shared/1")) == 1

    # Re-syncing is idempotent: already-verified artifact SHAs are not re-uploaded.
    first_uploads = uploaded_count
    assert first_uploads == 2  # trace + record
    receipts_again = ledger.sync_to_cloud(gated)
    assert uploaded_count == first_uploads
    assert receipts_again[0].status == "partial_sync"
    assert receipts_again[0].uploaded_artifacts == rc.uploaded_artifacts


def test_sync_hoists_query_once_and_cli_sync_drains_both_wal_and_records(server, monkeypatch, tmp_path, capsys):
    ledger_dir = tmp_path / "batch-ledger"
    ledger = LocalResearchLedger(ledger_dir, cloud_stream=False)
    for i in range(5):
        ledger.record_experiment(_exp(f"hoist-{i}", study="shared-study"), artifacts={"trace": f'{{"i":{i}}}'.encode()})

    # Also append a standalone WAL event to prove `hanzo-research sync` drains wal/ alongside records/.
    standalone_wal = ResearchWal.open(str(ledger_dir / "wal"), "hanzo-shared", cloud_stream=False)
    standalone_wal.append("controller_tick", {"step": 99})

    real_client = Research(base=server.url, api_key=HANZO, repo=".")
    query_calls = 0
    studies_calls = 0
    real_query = real_client.query
    real_studies = real_client.studies

    def _counted_query(*args: Any, **kwargs: Any) -> Any:
        nonlocal query_calls
        query_calls += 1
        return real_query(*args, **kwargs)

    def _counted_studies(*args: Any, **kwargs: Any) -> Any:
        nonlocal studies_calls
        studies_calls += 1
        return real_studies(*args, **kwargs)

    monkeypatch.setattr(real_client, "query", _counted_query)
    monkeypatch.setattr(real_client, "studies", _counted_studies)

    receipts = ledger.sync_to_cloud(real_client)
    assert len(receipts) == 5
    assert all(r.status == "synced_verified" and r.readback_verified for r in receipts)
    # Eliminated N+1: 1 query() call and 1 studies() call for all 5 records in the same study!
    assert query_calls == 1
    assert studies_calls == 1
    assert len(real_client.evidence_versions("wal://hanzo-shared/6")) == 1

    # Now append one more WAL-only event and run `hanzo-research sync --dir ...` to verify CLI drains WAL too.
    standalone_wal.append("post_sync_event", {"step": 100})
    monkeypatch.setenv("HANZO_API_KEY", HANZO)
    monkeypatch.setenv("RESEARCH_BASE", server.url)
    code = cli_main(["--base", server.url, "sync", "--dir", str(ledger_dir)])
    assert code == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out) == 5 and all(r["status"] == "synced_verified" for r in out)
    assert len(real_client.evidence_versions("wal://hanzo-shared/7")) == 1

