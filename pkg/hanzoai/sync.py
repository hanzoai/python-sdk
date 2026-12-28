"""Canonical `/v1/sync` client: event-driven sync links, `?refresh=true`, manual run, and webhooks."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, Mapping, Optional
from urllib.parse import quote

if TYPE_CHECKING:
    from hanzoai.client import Client

__all__ = ["Sync"]


def _seg(value: str) -> str:
    s = value.strip()
    if not s:
        raise ValueError("sync id must be non-empty")
    return quote(s, safe="")


class Sync:
    """Client for the `/v1/sync` event-driven synchronization control plane."""

    def __init__(self, client: "Client") -> None:
        self._client = client

    def list(self, *, refresh: bool = False) -> Dict[str, Any]:
        """List org sync links (`GET /v1/sync`), optionally triggering on-demand `?refresh=true`."""
        return self._client.read(
            "GET",
            "/v1/sync",
            query={"refresh": "true" if refresh else None},
        )

    def get(self, sync_id: str, *, refresh: bool = False) -> Dict[str, Any]:
        """Fetch one sync link (`GET /v1/sync/{id}`), optionally triggering `?refresh=true`."""
        return self._client.read(
            "GET",
            f"/v1/sync/{_seg(sync_id)}",
            query={"refresh": "true" if refresh else None},
        )

    def create(
        self,
        source: Mapping[str, Any],
        *,
        target: Optional[Mapping[str, Any]] = None,
        kind: str = "git",
        direction: Optional[str] = None,
        trigger: Optional[str] = None,
        actor: Optional[str] = None,
        run: bool = False,
    ) -> Dict[str, Any]:
        """Declare or upsert a sync link (`POST /v1/sync`)."""
        body: Dict[str, Any] = {
            "kind": kind,
            "source": dict(source),
            "target": dict(target) if target is not None else None,
            "direction": direction,
            "trigger": trigger,
            "actor": actor,
            "run": True if run else None,
        }
        return self._client.read("POST", "/v1/sync", body=body)

    def update(
        self,
        sync_id: str,
        *,
        direction: Optional[str] = None,
        trigger: Optional[str] = None,
        actor: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Update a sync link's policy (`PATCH /v1/sync/{id}`)."""
        body: Dict[str, Any] = {
            "direction": direction,
            "trigger": trigger,
            "actor": actor,
        }
        return self._client.read("PATCH", f"/v1/sync/{_seg(sync_id)}", body=body)

    def run(self, sync_id: str) -> Dict[str, Any]:
        """Trigger an immediate manual reconcile (`POST /v1/sync/{id}/run`)."""
        return self._client.read("POST", f"/v1/sync/{_seg(sync_id)}/run", body={})

    def webhook(
        self,
        kind: str,
        provider: str,
        *,
        locator: Optional[str] = None,
        ref: Optional[str] = None,
        after: Optional[str] = None,
        actor: Optional[str] = None,
        source_event_id: Optional[str] = None,
        idempotency_key: Optional[str] = None,
        payload: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Ingest an event-driven sync webhook (`POST /v1/sync/webhook`)."""
        body: Dict[str, Any] = {
            "kind": kind,
            "provider": provider,
            "locator": locator,
            "ref": ref,
            "after": after,
            "actor": actor,
            "sourceEventId": source_event_id,
            "idempotencyKey": idempotency_key,
            "payload": dict(payload) if payload is not None else None,
        }
        return self._client.read("POST", "/v1/sync/webhook", body=body)

    def delete(self, sync_id: str) -> Any:
        """Delete a sync link (`DELETE /v1/sync/{id}`)."""
        return self._client.read("DELETE", f"/v1/sync/{_seg(sync_id)}")
