"""Canonical `/v1/plugins` client (HIP-1505): native, oauth, key, channel, and mcp plugins."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, Mapping, Optional, Sequence
from urllib.parse import quote

if TYPE_CHECKING:
    from hanzoai.client import Client

__all__ = ["PLUGIN_KINDS", "Plugins"]

PLUGIN_KINDS = ("native", "oauth", "key", "channel", "mcp")


def _seg(value: str) -> str:
    s = value.strip()
    if not s:
        raise ValueError("plugin id must be non-empty")
    return quote(s, safe="")


def _validate_kind(kind: str) -> str:
    k = kind.strip().lower()
    if k not in PLUGIN_KINDS:
        raise ValueError(f"unsupported plugin kind {kind!r}; must be one of {', '.join(PLUGIN_KINDS)}")
    return k


class Plugins:
    """Client for the org-scoped `/v1/plugins` registry and remote MCP tool projection."""

    def __init__(self, client: "Client") -> None:
        self._client = client

    def list(self, *, kind: Optional[str] = None, refresh: bool = False) -> Dict[str, Any]:
        """List registered org plugins (`GET /v1/plugins`)."""
        validated_kind = _validate_kind(kind) if kind is not None else None
        return self._client.read(
            "GET",
            "/v1/plugins",
            query={
                "kind": validated_kind,
                "refresh": "true" if refresh else None,
            },
        )

    def create(
        self,
        name: str,
        kind: str,
        *,
        id: Optional[str] = None,
        description: Optional[str] = None,
        endpoint: Optional[str] = None,
        auth_header: Optional[str] = None,
        auth_ref: Optional[str] = None,
        auth_secret: Optional[str] = None,
        tools: Optional[Sequence[Mapping[str, Any]]] = None,
        discover: bool = False,
        enabled: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Register or update a plugin (`POST /v1/plugins`)."""
        body: Dict[str, Any] = {
            "id": id,
            "name": name,
            "kind": _validate_kind(kind),
            "description": description,
            "endpoint": endpoint,
            "authHeader": auth_header,
            "authRef": auth_ref,
            "authSecret": auth_secret,
            "tools": [dict(t) for t in tools] if tools is not None else None,
            "discover": True if discover else None,
            "enabled": enabled,
        }
        return self._client.read("POST", "/v1/plugins", body=body)

    def get(self, plugin_id: str, *, refresh: bool = False) -> Dict[str, Any]:
        """Fetch one plugin (`GET /v1/plugins/{id}`)."""
        return self._client.read(
            "GET",
            f"/v1/plugins/{_seg(plugin_id)}",
            query={"refresh": "true" if refresh else None},
        )

    def tools(self, *, refresh: bool = False) -> Dict[str, Any]:
        """List projected MCP tools across enabled `mcp` plugins (`GET /v1/plugins/tools`)."""
        return self._client.read(
            "GET",
            "/v1/plugins/tools",
            query={"refresh": "true" if refresh else None},
        )

    def discover(self, plugin_id: str) -> Dict[str, Any]:
        """Trigger singleflight-coalesced MCP `tools/list` discovery (`POST /v1/plugins/{id}/discover`)."""
        return self._client.read("POST", f"/v1/plugins/{_seg(plugin_id)}/discover", body={})

    def call(
        self,
        plugin_id: str,
        tool: str,
        arguments: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Invoke a remote MCP plugin tool (`POST /v1/plugins/{id}/call`)."""
        body: Dict[str, Any] = {
            "tool": tool,
            "arguments": dict(arguments) if arguments is not None else None,
        }
        return self._client.read("POST", f"/v1/plugins/{_seg(plugin_id)}/call", body=body)

    def delete(self, plugin_id: str) -> Any:
        """Delete a registered plugin (`DELETE /v1/plugins/{id}`)."""
        return self._client.read("DELETE", f"/v1/plugins/{_seg(plugin_id)}")
