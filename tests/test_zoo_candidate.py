"""Direct Science candidate serialization and authorization boundary checks."""

from __future__ import annotations

from hashlib import sha256
from unittest import TestCase

from hanzoai.zoo_index import IndexRecord, ScientificAttribution
from hanzoai.zoo_types import RunsOut, FamilyDetailOut, GenerationDetailOut

CANDIDATE = "sha256:" + sha256(__name__.encode()).hexdigest()
SCOPE = "private_included"


class TestCandidate(TestCase):
    def test_private_run_candidate(self) -> None:
        data = {
            "source": "run",
            "provenance": "unknown",
            "state": "done",
            "project": "science",
            "candidate_id": CANDIDATE,
        }
        run = {"id": "r", "attribution": data}
        self.assertEqual(ScientificAttribution.model_validate(data).candidate_id, CANDIDATE)
        self.assertIsNotNone(RunsOut.read({"visibility": SCOPE, "data": [run], "total": 1}).data[0].attribution)
        for cls in (FamilyDetailOut, GenerationDetailOut):
            with self.assertRaises(ValueError):
                cls.read({"visibility": "public", "recent_runs": [run]})
        with self.assertRaises(ValueError):
            RunsOut.read({"visibility": "public", "data": [run], "total": 1})
        for bad in (None, "", CANDIDATE.upper(), CANDIDATE[:-1], CANDIDATE[7:], CANDIDATE + "\n"):
            with self.assertRaises(ValueError) as rejected:
                ScientificAttribution.model_validate({**data, "candidate_id": bad})
            self.assertNotIn(CANDIDATE, str(rejected.exception))
        for patch in (
            {"source": "experiment"},
            {"project": ""},
            {"state": "retracted"},
            {"historical_import": True},
            {"conflict": True},
        ):
            with self.assertRaises(ValueError):
                ScientificAttribution.model_validate({**data, **patch})

    def test_candidate_citation_and_execution(self) -> None:
        who = {
            "source": "run",
            "provenance": "unknown",
            "state": "done",
            "project": "science",
            "candidate_id": CANDIDATE,
            "namespace": "gpu",
            "workflow_id": "q",
            "execution_id": "e",
            "attempt": 1,
        }
        evidence = IndexRecord.model_validate(
            {"source": "science", "kind": "evaluation", "id": "r", "run_id": "r", "attribution": who}
        )
        evidence.check_candidate("evaluations")
        with self.assertRaises(ValueError):
            evidence.check_candidate("models/m/lineage")
        job = {
            "namespace": "gpu",
            "job_id": "q",
            "run_id": "e",
            "attempt": 1,
            "heartbeat_state": "unknown",
            "state": "closed",
            "type": "evaluation",
        }
        row = {
            "id": "gpu/q/e/1",
            "source": "compute",
            "kind": "job",
            "job": job,
            "attribution": who,
            "run_id": "r",
            "cites": ["r"],
        }
        IndexRecord.model_validate(row).check_candidate("fleet")
        for patch in (
            {"job": {**job, "attempt": 2}},
            {"job": {**job, "run_id": "r"}},
            {"cites": ["r", "r"]},
            {"cites": ["e"]},
        ):
            with self.assertRaises(ValueError):
                IndexRecord.model_validate({**row, **patch}).check_candidate("fleet")
