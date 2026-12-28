"""Canonical `/v1/post` client: posts, partial updates, channels, publish, and analytics."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, Optional, Sequence
from urllib.parse import quote

if TYPE_CHECKING:
    from hanzoai.client import Client

__all__ = ["Post"]


def _seg(value: str) -> str:
    s = value.strip()
    if not s:
        raise ValueError("post id must be non-empty")
    return quote(s, safe="")


class Post:
    """Client for the canonical `/v1/post` publishing surface."""

    def __init__(self, client: "Client") -> None:
        self._client = client

    def list(
        self,
        *,
        status: Optional[str] = None,
        channel: Optional[str] = None,
        account_id: Optional[str] = None,
        group: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> Dict[str, Any]:
        """List organization posts (`GET /v1/post`)."""
        return self._client.read(
            "GET",
            "/v1/post",
            query={
                "status": status,
                "channel": channel,
                "accountId": account_id,
                "group": group,
                "limit": limit,
            },
        )

    def create(
        self,
        content: str,
        *,
        channel: Optional[str] = None,
        channels: Optional[Sequence[str]] = None,
        account_id: Optional[str] = None,
        account_ids: Optional[Sequence[str]] = None,
        group: Optional[str] = None,
        status: Optional[str] = None,
        schedule_at: Optional[int] = None,
        media: Optional[Sequence[str]] = None,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Create, draft, schedule, or immediately publish a post (`POST /v1/post`)."""
        body: Dict[str, Any] = {
            "content": content,
            "channel": channel,
            "channels": list(channels) if channels is not None else None,
            "accountId": account_id,
            "accountIds": list(account_ids) if account_ids is not None else None,
            "group": group,
            "status": status,
            "scheduleAt": schedule_at,
            "media": list(media) if media is not None else None,
            "idempotencyKey": idempotency_key,
        }
        return self._client.read("POST", "/v1/post", body=body)

    def channels(self) -> Any:
        """List connected publishing channels (`GET /v1/post/channels`)."""
        return self._client.read("GET", "/v1/post/channels")

    def get(self, post_id: str) -> Dict[str, Any]:
        """Fetch one post by ID (`GET /v1/post/{id}`)."""
        return self._client.read("GET", f"/v1/post/{_seg(post_id)}")

    def update(
        self,
        post_id: str,
        *,
        content: Optional[str] = None,
        channel: Optional[str] = None,
        status: Optional[str] = None,
        schedule_at: Optional[int] = None,
        media: Optional[Sequence[str]] = None,
        account_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Partially update one post (`PATCH /v1/post/{id}`)."""
        body: Dict[str, Any] = {
            "content": content,
            "channel": channel,
            "status": status,
            "scheduleAt": schedule_at,
            "media": list(media) if media is not None else None,
            "accountId": account_id,
        }
        return self._client.read("PATCH", f"/v1/post/{_seg(post_id)}", body=body)

    def replace(
        self,
        post_id: str,
        *,
        content: str,
        channel: Optional[str] = None,
        status: Optional[str] = None,
        schedule_at: Optional[int] = None,
        media: Optional[Sequence[str]] = None,
    ) -> Dict[str, Any]:
        """Replace one post (`PUT /v1/post/{id}`)."""
        body: Dict[str, Any] = {
            "content": content,
            "channel": channel,
            "status": status,
            "scheduleAt": schedule_at,
            "media": list(media) if media is not None else None,
        }
        return self._client.read("PUT", f"/v1/post/{_seg(post_id)}", body=body)

    def publish(self, post_id: str) -> Dict[str, Any]:
        """Publish an existing draft or scheduled post immediately (`POST /v1/post/{id}/publish`)."""
        return self._client.read("POST", f"/v1/post/{_seg(post_id)}/publish", body={})

    def analytics(self, post_id: str, *, days: Optional[int] = None) -> Dict[str, Any]:
        """Fetch delivery and engagement analytics for one post (`GET /v1/post/{id}/analytics`)."""
        return self._client.read(
            "GET",
            f"/v1/post/{_seg(post_id)}/analytics",
            query={"days": days},
        )

    def delete(self, post_id: str) -> Any:
        """Delete one post (`DELETE /v1/post/{id}`)."""
        return self._client.read("DELETE", f"/v1/post/{_seg(post_id)}")
