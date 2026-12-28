"""Private Science declarations are separate from execution records."""

from __future__ import annotations

import sys
import json
import subprocess
from typing import Any, cast
from pathlib import Path
from datetime import UTC, datetime, timedelta
from unittest import TestCase

from hanzoai.zoo import FleetOut, AgentHeartbeatIn, _clean_query
from hanzoai.zoo_fleet import heartbeat_body


class TestScientists(TestCase):
    def test_facade_import(self) -> None:
        # Start fresh so another test's explicit Client import cannot mask eager loading.
        pkg = Path(__file__).resolve().parents[1] / "pkg"
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                """
import sys
sys.path[:0] = sys.argv[1:]
from hanzo import zoo
from hanzoai.zoo import ScientistDeclaration, AgentReport
assert zoo.ScientistDeclaration is ScientistDeclaration and zoo.AgentReport is AgentReport
assert "Client" in dir(zoo) and "Client" in zoo.__all__ and "Client" not in vars(zoo)
assert "hanzoai.client" not in sys.modules and "hanzoai.cloud" not in sys.modules
""",
                str(pkg / "hanzo" / "src"),
                str(pkg),
            ],
            check=True,
            timeout=60,
        )

    def test_declaration_encoding(self) -> None:
        report: AgentHeartbeatIn = {"agent_id": "session", "phase": "eval"}
        self.assertNotIn("declared_autonomous", heartbeat_body(report))
        for flag in (True, False):
            request = heartbeat_body({**report, "declared_autonomous": flag})
            self.assertIs(json.loads(json.dumps(request))["declared_autonomous"], flag)
            self.assertEqual(_clean_query({"include_scientists": flag}), {"include_scientists": str(flag).lower()})
        for patch in ({"verified": True}, {"autonomous": True}, {"declared_autonomous": "true"}):
            with self.assertRaises(ValueError):
                heartbeat_body(cast(AgentHeartbeatIn, {**report, **patch}))

    def test_fleet_scope(self) -> None:
        now = datetime.now(UTC)
        legacy: dict[str, Any] = {
            "org": "org",
            "generated_at": now.isoformat(),
            "visibility": "private_included",
            "sources": {"research": "omitted"},
            "agents": [],
            "alerts": [],
            "data": [],
            "total": 0,
            "summary": dict.fromkeys(
                ("active_agents", "stale_agents", "idle_machines", "active_models", "alerts_count"), 0
            ),
        }
        self.assertIsNone(FleetOut.model_validate(legacy).scientist_source)
        for source in ("omitted", "unavailable", "unsupported", "ready"):
            page = FleetOut.model_validate({**legacy, "project": "lab", "scientist_source": source, "scientists": []})
            self.assertEqual(page.scientists, ())
            page.check_scientists(True)
            if source != "omitted":
                with self.assertRaises(ValueError):
                    page.check_scientists(False)
        row = {
            "agent_id": "session",
            "source": "declared",
            "project": "lab",
            "host": "controller",
            "status": "active",
            "last_seen": now.isoformat(),
            "expires_at": (now + timedelta(minutes=1)).isoformat(),
            "autonomous": False,
        }
        raw = {**legacy, "project": "lab", "scientist_source": "ready", "scientists": [row]}
        result = FleetOut.model_validate_json(json.dumps(raw))
        result.check_scientists(True)
        self.assertIsNotNone(result.scientists)
        assert result.scientists
        self.assertIs(result.scientists[0].autonomous, False)
        self.assertEqual((result.total, result.summary.active_agents), (0, 0))
        with self.assertRaises(ValueError):
            result.check_scientists(False)
        for scope in ("own_reports", "project"):
            self.assertEqual(FleetOut.model_validate({**raw, "scientist_scope": scope}).scientist_scope, scope)
        for bad in (
            {"scientist_scope": "org"},
            {"scientist_source": "unavailable", "scientist_scope": "project", "scientists": []},
            {"project": "other"},
            {"visibility": "public"},
            {"scientist_source": "unavailable"},
            {"scientists": None},
            {"scientist_source": "verified"},
        ):
            with self.assertRaises(ValueError):
                FleetOut.model_validate({**raw, **bad})
        for field in ("source", "target_model", "verified", "worker", "candidate_id", "autonomous"):
            with self.assertRaises(ValueError):
                FleetOut.model_validate({**raw, "scientists": [{**row, field: "verified"}]})
