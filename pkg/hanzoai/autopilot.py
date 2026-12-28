"""Canonical `/v1/autopilot` client: IFTTT rules, flow compilation, flows, and runs."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, Mapping, Optional
from urllib.parse import quote

if TYPE_CHECKING:
    from hanzoai.client import Client

__all__ = ["Autopilot"]


def _seg(value: str, label: str = "id") -> str:
    s = value.strip()
    if not s:
        raise ValueError(f"{label} must be non-empty")
    return quote(s, safe="")


class Autopilot:
    """Client for the canonical `/v1/autopilot` IFTTT rules, flows, and runs surface."""

    def __init__(self, client: "Client") -> None:
        self._client = client

    def compile(self, rule: Mapping[str, Any]) -> Dict[str, Any]:
        """Compile a declarative IFTTT rule onto `/v1/flows` (`POST /v1/autopilot/compile`)."""
        return self._client.read("POST", "/v1/autopilot/compile", body=dict(rule))

    def list_rules(self) -> Dict[str, Any]:
        """List autopilot rules (`GET /v1/autopilot/rules`)."""
        return self._client.read("GET", "/v1/autopilot/rules")

    def create_rule(self, rule: Mapping[str, Any]) -> Dict[str, Any]:
        """Create an autopilot rule (`POST /v1/autopilot/rules`)."""
        return self._client.read("POST", "/v1/autopilot/rules", body=dict(rule))

    def get_rule(self, rule_id: str) -> Dict[str, Any]:
        """Fetch one autopilot rule (`GET /v1/autopilot/rules/{id}`)."""
        return self._client.read("GET", f"/v1/autopilot/rules/{_seg(rule_id, 'rule_id')}")

    def delete_rule(self, rule_id: str) -> Any:
        """Delete one autopilot rule (`DELETE /v1/autopilot/rules/{id}`)."""
        return self._client.read("DELETE", f"/v1/autopilot/rules/{_seg(rule_id, 'rule_id')}")

    def compile_flow(self, flow_id: str) -> Dict[str, Any]:
        """Compile an existing autopilot flow to `hanzo.flow/v1` (`GET /v1/autopilot/flows/{id}/compile`)."""
        return self._client.read("GET", f"/v1/autopilot/flows/{_seg(flow_id, 'flow_id')}/compile")

    def list_flows(self) -> Dict[str, Any]:
        """List autopilot flows (`GET /v1/autopilot/flows`)."""
        return self._client.read("GET", "/v1/autopilot/flows")

    def get_flow(self, flow_id: str) -> Dict[str, Any]:
        """Fetch one autopilot flow (`GET /v1/autopilot/flows/{id}`)."""
        return self._client.read("GET", f"/v1/autopilot/flows/{_seg(flow_id, 'flow_id')}")

    def run_flow(self, flow_id: str, payload: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
        """Trigger an autopilot flow (`POST /v1/autopilot/flows/{id}/run`)."""
        return self._client.read(
            "POST",
            f"/v1/autopilot/flows/{_seg(flow_id, 'flow_id')}/run",
            body=dict(payload) if payload is not None else {},
        )

    def enable_flow(self, flow_id: str) -> Dict[str, Any]:
        """Enable an autopilot flow (`POST /v1/autopilot/flows/{id}/enable`)."""
        return self._client.read("POST", f"/v1/autopilot/flows/{_seg(flow_id, 'flow_id')}/enable", body={})

    def disable_flow(self, flow_id: str) -> Dict[str, Any]:
        """Disable an autopilot flow (`POST /v1/autopilot/flows/{id}/disable`)."""
        return self._client.read("POST", f"/v1/autopilot/flows/{_seg(flow_id, 'flow_id')}/disable", body={})

    def delete_flow(self, flow_id: str) -> Any:
        """Delete an autopilot flow (`DELETE /v1/autopilot/flows/{id}`)."""
        return self._client.read("DELETE", f"/v1/autopilot/flows/{_seg(flow_id, 'flow_id')}")

    def list_runs(self) -> Dict[str, Any]:
        """List autopilot execution runs (`GET /v1/autopilot/runs`)."""
        return self._client.read("GET", "/v1/autopilot/runs")

    def get_run(self, run_id: str) -> Dict[str, Any]:
        """Fetch one autopilot run (`GET /v1/autopilot/runs/{id}`)."""
        return self._client.read("GET", f"/v1/autopilot/runs/{_seg(run_id, 'run_id')}")
