"""Typed client for the ``/v1/zoo/*`` Global AI Zoo API.

Covers all 10 canonical AI species (``zen`` 1–8, ``kai``, ``enso``, ``sekai``,
``jin``, ``satori``, ``zoo``, ``search``, ``guard``, ``agents``), durable
generation management mutations, unified binary ZAP v2 realtime
(``POST /v1/zap`` replay + ``/v1/ws`` live stream, zero polling), and the
dashboard URL.
"""

from __future__ import annotations

import json
import asyncio
from typing import TYPE_CHECKING, Any, Dict, Union, Mapping, Optional
from urllib.parse import quote, urlencode
from collections.abc import Iterator, AsyncIterator

from hanzoai.wire import Reply
from hanzoai.token import Token
from hanzoai.usage import refusal
from hanzoai.answer import Fault, value
from hanzoai.zoo_zap import (
    ZOO_ZAP_CONTENT_TYPE,
    ZOO_ZAP_ENDPOINT,
    ZOO_ZAP_METHOD_SUBSCRIBE,
    ZOO_ZAP_PROTOCOL,
    ZOO_ZAP_WS_ENDPOINT,
    aiter_zap_ws_pushes,
    build_zap_request,
    decode_zap_error_detail,
    decode_zap_event_push,
    decode_zap_subscribe_ack,
    encode_zap_subscribe,
    is_zap_event_push,
    iter_zap_ws_pushes,
    parse_zap_frames,
    strip_bearer_prefix,
    to_ws_base,
    zoo_realtime_subjects,
    zoo_subject,
)
from hanzoai.zoo_types import (
    SPECIES,
    ZOO_STREAM_EVENTS,
    AuditCheck,
    ChainOut,
    CommonsArtifact,
    CommonsOut,
    DatasetsOut,
    FamiliesOut,
    FamilyDetailOut,
    FamilyReadiness,
    FamilySummary,
    FederatedOut,
    FormatVariant,
    GateStatus,
    GenerationDetailOut,
    GenerationLease,
    GenerationRecord,
    GlobalSpeciesSummary,
    HealthOut,
    HealthUpstreams,
    LeaseOut,
    MemoryBank,
    MemoryBanksOut,
    ModelDetailOut,
    ModelsOut,
    OverviewOut,
    PostUpdateOut,
    ReleaseIndexEntry,
    ReleaseIndexGroup,
    ReleaseIndexOut,
    ReleaseIndexSummary,
    RunsOut,
    StatusUpdate,
    UpdatesOut,
    UpstreamStatus,
    WeightAudit,
    WeightAuditChecks,
    WeightAuditOut,
    ZooDataset,
    ZooModel,
    ZooRealtime,
    ZooRealtimeConfig,
    ZooRealtimeSubjects,
    ZooReplayOut,
    ZooRun,
    ZooStreamEvent,
)

if TYPE_CHECKING:
    from hanzoai.client import Client

__all__ = [
    "SPECIES",
    "ZOO_STREAM_EVENTS",
    "ZooRealtimeSubjects",
    "ZooRealtime",
    "ZooRealtimeConfig",
    "ZooReplayOut",
    "ZooStreamEvent",
    "UpstreamStatus",
    "HealthUpstreams",
    "HealthOut",
    "OverviewOut",
    "FormatVariant",
    "GateStatus",
    "GenerationLease",
    "LeaseOut",
    "AuditCheck",
    "WeightAuditChecks",
    "WeightAudit",
    "WeightAuditOut",
    "ReleaseIndexSummary",
    "ReleaseIndexEntry",
    "ReleaseIndexGroup",
    "ReleaseIndexOut",
    "GenerationRecord",
    "FamilyReadiness",
    "FamilySummary",
    "GlobalSpeciesSummary",
    "StatusUpdate",
    "FamiliesOut",
    "FamilyDetailOut",
    "GenerationDetailOut",
    "PostUpdateOut",
    "UpdatesOut",
    "ZooModel",
    "ModelsOut",
    "ModelDetailOut",
    "ZooDataset",
    "DatasetsOut",
    "ZooRun",
    "RunsOut",
    "FederatedOut",
    "ChainOut",
    "MemoryBank",
    "MemoryBanksOut",
    "CommonsArtifact",
    "CommonsOut",
    "Zoo",
    "AsyncZoo",
]


def _clean_query(params: Mapping[str, Any]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for k, v in params.items():
        if v is None or v == "":
            continue
        if isinstance(v, bool):
            out[k] = "true" if v else "false"
        else:
            out[k] = str(v)
    return out


def _encode_seg(seg: str) -> str:
    return quote(str(seg), safe="")


# ── Sync & Async Zoo clients ─────────────────────────────────────────────────


def _has_credentials(client: "Client") -> bool:
    cred = getattr(client, "credential", None)
    if cred is None:
        return False
    if isinstance(cred, Token):
        return bool(cred.id and cred.secret)
    return True


def _decode_response(response: Any) -> Reply:
    raw = response.data
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", "replace")
    body: Any = raw
    if isinstance(raw, str) and raw:
        try:
            body = json.loads(raw)
        except ValueError:
            body = raw
    getheader = getattr(response, "getheader", None)
    req_id = (getheader("x-request-id", "") if callable(getheader) else "") or ""
    return Reply(status=response.status, body=body if raw else None, request=req_id)


def _matches_event_filter(
    ev: ZooStreamEvent,
    species: Optional[str],
    family: Optional[str],
) -> bool:
    if species and ev.species and ev.species.lower() != species.lower():
        return False
    if family and ev.family and ev.family.lower() != family.lower():
        return False
    return True


def _zap_fault(status: int, body: bytes, request: str = "") -> Fault:
    code, detail = decode_zap_error_detail(body, status)
    return Fault(status, code=code, reason=detail, request=request)


class Zoo:
    """``client.zoo`` — synchronous typed client for ``/v1/zoo/*``."""

    def __init__(self, client: "Client") -> None:
        self.client = client

    def _call(
        self,
        method: str,
        path: str,
        *,
        query: Optional[Mapping[str, Any]] = None,
        body: Any = None,
    ) -> Any:
        cleaned = _clean_query(query or {})
        if _has_credentials(self.client):
            return self.client.read(method, path, query=cleaned or None, body=body)
        url = self.client.base + path + (("?" + urlencode(cleaned)) if cleaned else "")
        headers: Dict[str, str] = {"Accept": "application/json"}
        payload: Any = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            payload = {k: v for k, v in body.items() if v is not None} if isinstance(body, Mapping) else body
        resp = self.client.rest_client.request(method, url, headers=headers, body=payload)
        resp.read()
        reply = _decode_response(resp)
        stop = refusal(reply)
        if stop:
            raise stop
        return value(reply)

    def _zap_cap(self, *, include_private: Optional[bool], refresh: bool = False) -> bytes:
        if not include_private or not _has_credentials(self.client):
            return b""
        if refresh:
            self.client.credential.invalidate()
        tok = self.client.credential.token()
        return strip_bearer_prefix(tok).encode("utf-8") if tok else b""

    def _post_zap_raw(self, payload: bytes) -> tuple[int, bytes, str]:
        url = f"{self.client.base}{ZOO_ZAP_ENDPOINT}"
        resp = self.client.rest_client.pool_manager.request(
            "POST",
            url,
            body=payload,
            headers={
                "Content-Type": ZOO_ZAP_CONTENT_TYPE,
                "Accept": ZOO_ZAP_CONTENT_TYPE,
            },
        )
        req_id = resp.headers.get("x-request-id", "") if hasattr(resp, "headers") else ""
        return int(resp.status), bytes(resp.data or b""), req_id

    def overview(self, *, org: Optional[str] = None, include_private: Optional[bool] = None) -> OverviewOut:
        return OverviewOut.read(
            self._call("GET", "/v1/zoo/overview", query={"org": org, "include_private": include_private})
        )

    def families(
        self,
        *,
        species: Optional[str] = None,
        family: Optional[str] = None,
        q: Optional[str] = None,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
    ) -> FamiliesOut:
        return FamiliesOut.read(
            self._call(
                "GET",
                "/v1/zoo/families",
                query={"species": species, "family": family, "q": q, "org": org, "include_private": include_private},
            )
        )

    def family(
        self,
        family: str,
        *,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
    ) -> FamilyDetailOut:
        return FamilyDetailOut.read(
            self._call(
                "GET",
                f"/v1/zoo/families/{_encode_seg(family)}",
                query={"org": org, "include_private": include_private},
            )
        )

    def generation(
        self,
        family: str,
        gen: str,
        *,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
    ) -> GenerationDetailOut:
        return GenerationDetailOut.read(
            self._call(
                "GET",
                f"/v1/zoo/families/{_encode_seg(family)}/generations/{_encode_seg(gen)}",
                query={"org": org, "include_private": include_private},
            )
        )

    def update_generation(
        self,
        family: str,
        gen: str,
        body: Optional[Mapping[str, Any]] = None,
        **fields: Any,
    ) -> GenerationDetailOut:
        payload = {**(dict(body) if body else {}), **fields}
        return GenerationDetailOut.read(
            self._call(
                "PUT",
                f"/v1/zoo/families/{_encode_seg(family)}/generations/{_encode_seg(gen)}",
                body=payload,
            )
        )

    def post_update(
        self,
        family: str,
        gen: str,
        body: Optional[Mapping[str, Any]] = None,
        **fields: Any,
    ) -> PostUpdateOut:
        payload = {**(dict(body) if body else {}), **fields}
        return PostUpdateOut.read(
            self._call(
                "POST",
                f"/v1/zoo/families/{_encode_seg(family)}/generations/{_encode_seg(gen)}/updates",
                body=payload,
            )
        )

    def claim(
        self,
        family: str,
        gen: str,
        body: Optional[Mapping[str, Any]] = None,
        **fields: Any,
    ) -> LeaseOut:
        payload = {**(dict(body) if body else {}), **fields}
        return LeaseOut.read(
            self._call(
                "POST",
                f"/v1/zoo/families/{_encode_seg(family)}/generations/{_encode_seg(gen)}/claim",
                body=payload,
            )
        )

    def renew(
        self,
        family: str,
        gen: str,
        body: Optional[Mapping[str, Any]] = None,
        **fields: Any,
    ) -> LeaseOut:
        payload = {**(dict(body) if body else {}), **fields}
        return LeaseOut.read(
            self._call(
                "POST",
                f"/v1/zoo/families/{_encode_seg(family)}/generations/{_encode_seg(gen)}/renew",
                body=payload,
            )
        )

    def release(
        self,
        family: str,
        gen: str,
        body: Optional[Mapping[str, Any]] = None,
        **fields: Any,
    ) -> LeaseOut:
        payload = {**(dict(body) if body else {}), **fields}
        return LeaseOut.read(
            self._call(
                "POST",
                f"/v1/zoo/families/{_encode_seg(family)}/generations/{_encode_seg(gen)}/release",
                body=payload,
            )
        )

    def release_index(
        self,
        *,
        species: Optional[str] = None,
        family: Optional[str] = None,
        status: Optional[str] = None,
        confirmed: Optional[Union[bool, str]] = None,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
    ) -> ReleaseIndexOut:
        return ReleaseIndexOut.read(
            self._call(
                "GET",
                "/v1/zoo/release-index",
                query={
                    "species": species,
                    "family": family,
                    "status": status,
                    "confirmed": confirmed,
                    "org": org,
                    "include_private": include_private,
                },
            )
        )

    def record_audit(
        self,
        family: str,
        gen: str,
        body: Optional[Mapping[str, Any]] = None,
        **fields: Any,
    ) -> WeightAuditOut:
        payload = {**(dict(body) if body else {}), **fields}
        return WeightAuditOut.read(
            self._call(
                "POST",
                f"/v1/zoo/families/{_encode_seg(family)}/generations/{_encode_seg(gen)}/audits",
                body=payload,
            )
        )

    def confirm_audit(
        self,
        family: str,
        gen: str,
        body: Optional[Mapping[str, Any]] = None,
        **fields: Any,
    ) -> WeightAuditOut:
        payload = {**(dict(body) if body else {}), **fields}
        return WeightAuditOut.read(
            self._call(
                "POST",
                f"/v1/zoo/families/{_encode_seg(family)}/generations/{_encode_seg(gen)}/confirm",
                body=payload,
            )
        )

    def updates(
        self,
        *,
        species: Optional[str] = None,
        family: Optional[str] = None,
        generation: Optional[str] = None,
        kind: Optional[str] = None,
        limit: Optional[int] = None,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
    ) -> UpdatesOut:
        return UpdatesOut.read(
            self._call(
                "GET",
                "/v1/zoo/updates",
                query={
                    "species": species,
                    "family": family,
                    "generation": generation,
                    "kind": kind,
                    "limit": limit,
                    "org": org,
                    "include_private": include_private,
                },
            )
        )

    def models(
        self,
        *,
        family: Optional[str] = None,
        status: Optional[str] = None,
        q: Optional[str] = None,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
    ) -> ModelsOut:
        return ModelsOut.read(
            self._call(
                "GET",
                "/v1/zoo/models",
                query={"family": family, "status": status, "q": q, "org": org, "include_private": include_private},
            )
        )

    def model(
        self,
        id: str,
        *,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
    ) -> ModelDetailOut:
        return ModelDetailOut.read(
            self._call(
                "GET",
                f"/v1/zoo/models/{_encode_seg(id)}",
                query={"org": org, "include_private": include_private},
            )
        )

    def runs(
        self,
        *,
        study: Optional[str] = None,
        system: Optional[str] = None,
        model: Optional[str] = None,
        domain: Optional[str] = None,
        benchmark: Optional[str] = None,
        scientist: Optional[str] = None,
        outcome: Optional[str] = None,
        q: Optional[str] = None,
        limit: Optional[int] = None,
        cursor: Optional[str] = None,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
    ) -> RunsOut:
        return RunsOut.read(
            self._call(
                "GET",
                "/v1/zoo/runs",
                query={
                    "study": study,
                    "system": system,
                    "model": model if model is not None else system,
                    "domain": domain,
                    "benchmark": benchmark,
                    "scientist": scientist,
                    "outcome": outcome,
                    "q": q,
                    "limit": limit,
                    "cursor": cursor,
                    "org": org,
                    "include_private": include_private,
                },
            )
        )

    def datasets(
        self,
        *,
        domain: Optional[str] = None,
        q: Optional[str] = None,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
    ) -> DatasetsOut:
        return DatasetsOut.read(
            self._call(
                "GET",
                "/v1/zoo/datasets",
                query={"domain": domain, "q": q, "org": org, "include_private": include_private},
            )
        )

    def commons(
        self,
        *,
        kind: Optional[str] = None,
        scope: Optional[str] = None,
        compatible_model: Optional[str] = None,
        q: Optional[str] = None,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
    ) -> CommonsOut:
        return CommonsOut.read(
            self._call(
                "GET",
                "/v1/zoo/commons",
                query={
                    "kind": kind,
                    "scope": scope,
                    "compatible_model": compatible_model,
                    "q": q,
                    "org": org,
                    "include_private": include_private,
                },
            )
        )

    def commons_artifact(
        self,
        id: str,
        *,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
    ) -> CommonsArtifact:
        return CommonsArtifact.read(
            self._call(
                "GET",
                f"/v1/zoo/commons/{_encode_seg(id)}",
                query={"org": org, "include_private": include_private},
            )
        )

    def memory_banks(
        self,
        *,
        kind: Optional[str] = None,
        scope: Optional[str] = None,
        compatible_model: Optional[str] = None,
        q: Optional[str] = None,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
    ) -> MemoryBanksOut:
        return MemoryBanksOut.read(
            self._call(
                "GET",
                "/v1/zoo/memory-banks",
                query={
                    "kind": kind,
                    "scope": scope,
                    "compatible_model": compatible_model,
                    "q": q,
                    "org": org,
                    "include_private": include_private,
                },
            )
        )

    def memory_bank(
        self,
        id: str,
        *,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
    ) -> MemoryBank:
        return MemoryBank.read(
            self._call(
                "GET",
                f"/v1/zoo/memory-banks/{_encode_seg(id)}",
                query={"org": org, "include_private": include_private},
            )
        )

    def federated(self, *, org: Optional[str] = None, include_private: Optional[bool] = None) -> FederatedOut:
        return FederatedOut.read(
            self._call("GET", "/v1/zoo/federated", query={"org": org, "include_private": include_private})
        )

    def chain(self) -> ChainOut:
        return ChainOut.read(self._call("GET", "/v1/zoo/chain"))

    def health(self) -> HealthOut:
        return HealthOut.read(self._call("GET", "/v1/zoo/health"))

    def realtime_config(self, org: Optional[str] = None) -> ZooRealtimeConfig:
        """Canonical ZAP v2 realtime endpoints and public/private subjects."""
        subjects = zoo_realtime_subjects(org)
        base = self.client.base.rstrip("/")
        return ZooRealtimeConfig(
            protocol=ZOO_ZAP_PROTOCOL,
            endpoint=f"{base}{ZOO_ZAP_ENDPOINT}",
            ws_endpoint=f"{to_ws_base(base)}{ZOO_ZAP_WS_ENDPOINT}",
            subjects=ZooRealtimeSubjects(public=subjects["public"], private=subjects["private"]),
        )

    def subscribe_replay(
        self,
        *,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
        cursor: int = 0,
        species: Optional[str] = None,
        family: Optional[str] = None,
    ) -> ZooReplayOut:
        """Replay missed Zoo events from ``cursor`` over binary ``POST /v1/zap`` (opcode ``0x0010``)."""
        topic = zoo_subject(org, include_private)
        sub_id = 1
        promise_id = 1

        def _send(refresh: bool) -> tuple[int, bytes, str]:
            cap = self._zap_cap(include_private=include_private, refresh=refresh)
            req_env = build_zap_request(
                ZOO_ZAP_METHOD_SUBSCRIBE,
                promise_id,
                cap=cap,
                payload=encode_zap_subscribe(sub_id, cursor, topic),
            )
            return self._post_zap_raw(req_env)

        status, raw, req_id = _send(False)
        if status == 401 and include_private and _has_credentials(self.client):
            status, raw, req_id = _send(True)
        if not 200 <= status <= 299:
            raise _zap_fault(status, raw, req_id)

        frames = parse_zap_frames(raw)
        if (
            len(frames) == 1
            and frames[0].status == 401
            and include_private
            and _has_credentials(self.client)
        ):
            status, raw, req_id = _send(True)
            if not 200 <= status <= 299:
                raise _zap_fault(status, raw, req_id)
            frames = parse_zap_frames(raw)

        ack_sub_id = sub_id
        latest_seq = 0
        events: list[ZooStreamEvent] = []
        for frame in frames:
            if not 200 <= frame.status <= 299:
                raise _zap_fault(frame.status, frame.body, req_id)
            if is_zap_event_push(frame.body):
                push = decode_zap_event_push(frame.body)
                ev = ZooStreamEvent.from_zap_push(push)
                if _matches_event_filter(ev, species, family):
                    events.append(ev)
                if push.seq > latest_seq:
                    latest_seq = push.seq
            elif frame.promise_id == promise_id and len(frame.body) >= 13:
                ack = decode_zap_subscribe_ack(frame.body)
                ack_sub_id = ack.sub_id
                latest_seq = ack.latest_seq
        return ZooReplayOut(sub_id=ack_sub_id, latest_seq=latest_seq, topic=topic, events=tuple(events))

    def stream(
        self,
        *,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
        cursor: int = 0,
        species: Optional[str] = None,
        family: Optional[str] = None,
        timeout: Optional[float] = 30.0,
    ) -> Iterator[ZooStreamEvent]:
        """Live binary WebSocket ZAP v2 stream on ``/v1/ws`` (``0x0010``/``0x0013``/``0x0012``)."""
        cfg = self.realtime_config(org)
        topic = cfg.subjects.private if include_private else cfg.subjects.public
        for push in iter_zap_ws_pushes(
            cfg.ws_endpoint,
            topic,
            cursor,
            lambda refresh: self._zap_cap(include_private=include_private, refresh=refresh),
            lambda st, body: _zap_fault(st, body),
            can_refresh=bool(include_private and _has_credentials(self.client)),
            timeout=timeout,
        ):
            ev = ZooStreamEvent.from_zap_push(push)
            if _matches_event_filter(ev, species, family):
                yield ev

    async def astream(
        self,
        *,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
        cursor: int = 0,
        species: Optional[str] = None,
        family: Optional[str] = None,
        timeout: Optional[float] = 30.0,
    ) -> AsyncIterator[ZooStreamEvent]:
        """Async live binary WebSocket ZAP v2 stream on ``/v1/ws`` (``0x0010``/``0x0013``/``0x0012``)."""
        cfg = self.realtime_config(org)
        topic = cfg.subjects.private if include_private else cfg.subjects.public
        async for push in aiter_zap_ws_pushes(
            cfg.ws_endpoint,
            topic,
            cursor,
            lambda refresh: self._zap_cap(include_private=include_private, refresh=refresh),
            lambda st, body: _zap_fault(st, body),
            can_refresh=bool(include_private and _has_credentials(self.client)),
            timeout=timeout,
        ):
            ev = ZooStreamEvent.from_zap_push(push)
            if _matches_event_filter(ev, species, family):
                yield ev

    def dashboard_url(self) -> str:
        """Canonical browser URL for the Global AI Zoo Dashboard."""
        return f"{self.client.base}/v1/zoo/dashboard"


class AsyncZoo:
    """Async typed facade over :class:`Zoo` for ``asyncio`` callers."""

    def __init__(self, client: "Client") -> None:
        self._sync = Zoo(client)

    async def overview(self, **kwargs: Any) -> OverviewOut:
        return await asyncio.to_thread(self._sync.overview, **kwargs)

    async def families(self, **kwargs: Any) -> FamiliesOut:
        return await asyncio.to_thread(self._sync.families, **kwargs)

    async def family(self, family: str, **kwargs: Any) -> FamilyDetailOut:
        return await asyncio.to_thread(self._sync.family, family, **kwargs)

    async def generation(self, family: str, gen: str, **kwargs: Any) -> GenerationDetailOut:
        return await asyncio.to_thread(self._sync.generation, family, gen, **kwargs)

    async def update_generation(
        self,
        family: str,
        gen: str,
        body: Optional[Mapping[str, Any]] = None,
        **fields: Any,
    ) -> GenerationDetailOut:
        return await asyncio.to_thread(self._sync.update_generation, family, gen, body, **fields)

    async def post_update(
        self,
        family: str,
        gen: str,
        body: Optional[Mapping[str, Any]] = None,
        **fields: Any,
    ) -> PostUpdateOut:
        return await asyncio.to_thread(self._sync.post_update, family, gen, body, **fields)

    async def claim(
        self,
        family: str,
        gen: str,
        body: Optional[Mapping[str, Any]] = None,
        **fields: Any,
    ) -> LeaseOut:
        return await asyncio.to_thread(self._sync.claim, family, gen, body, **fields)

    async def renew(
        self,
        family: str,
        gen: str,
        body: Optional[Mapping[str, Any]] = None,
        **fields: Any,
    ) -> LeaseOut:
        return await asyncio.to_thread(self._sync.renew, family, gen, body, **fields)

    async def release(
        self,
        family: str,
        gen: str,
        body: Optional[Mapping[str, Any]] = None,
        **fields: Any,
    ) -> LeaseOut:
        return await asyncio.to_thread(self._sync.release, family, gen, body, **fields)

    async def release_index(self, **kwargs: Any) -> ReleaseIndexOut:
        return await asyncio.to_thread(self._sync.release_index, **kwargs)

    async def record_audit(
        self,
        family: str,
        gen: str,
        body: Optional[Mapping[str, Any]] = None,
        **fields: Any,
    ) -> WeightAuditOut:
        return await asyncio.to_thread(self._sync.record_audit, family, gen, body, **fields)

    async def confirm_audit(
        self,
        family: str,
        gen: str,
        body: Optional[Mapping[str, Any]] = None,
        **fields: Any,
    ) -> WeightAuditOut:
        return await asyncio.to_thread(self._sync.confirm_audit, family, gen, body, **fields)

    async def updates(self, **kwargs: Any) -> UpdatesOut:
        return await asyncio.to_thread(self._sync.updates, **kwargs)

    async def models(self, **kwargs: Any) -> ModelsOut:
        return await asyncio.to_thread(self._sync.models, **kwargs)

    async def model(self, id: str, **kwargs: Any) -> ModelDetailOut:
        return await asyncio.to_thread(self._sync.model, id, **kwargs)

    async def runs(self, **kwargs: Any) -> RunsOut:
        return await asyncio.to_thread(self._sync.runs, **kwargs)

    async def datasets(self, **kwargs: Any) -> DatasetsOut:
        return await asyncio.to_thread(self._sync.datasets, **kwargs)

    async def commons(self, **kwargs: Any) -> CommonsOut:
        return await asyncio.to_thread(self._sync.commons, **kwargs)

    async def commons_artifact(self, id: str, **kwargs: Any) -> CommonsArtifact:
        return await asyncio.to_thread(self._sync.commons_artifact, id, **kwargs)

    async def memory_banks(self, **kwargs: Any) -> MemoryBanksOut:
        return await asyncio.to_thread(self._sync.memory_banks, **kwargs)

    async def memory_bank(self, id: str, **kwargs: Any) -> MemoryBank:
        return await asyncio.to_thread(self._sync.memory_bank, id, **kwargs)

    async def federated(self, **kwargs: Any) -> FederatedOut:
        return await asyncio.to_thread(self._sync.federated, **kwargs)

    async def chain(self) -> ChainOut:
        return await asyncio.to_thread(self._sync.chain)

    async def health(self) -> HealthOut:
        return await asyncio.to_thread(self._sync.health)

    def realtime_config(self, org: Optional[str] = None) -> ZooRealtimeConfig:
        return self._sync.realtime_config(org)

    async def subscribe_replay(self, **kwargs: Any) -> ZooReplayOut:
        return await asyncio.to_thread(self._sync.subscribe_replay, **kwargs)

    async def stream(self, **kwargs: Any) -> AsyncIterator[ZooStreamEvent]:
        async for ev in self._sync.astream(**kwargs):
            yield ev

    def dashboard_url(self) -> str:
        return self._sync.dashboard_url()
