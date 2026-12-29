"""Hanzo Zoo research workspace, release evidence and network projections."""

from __future__ import annotations

import json
import asyncio
from typing import TYPE_CHECKING, Any, Dict, Unpack, Mapping, Optional
from urllib.parse import quote, urlencode
from collections.abc import Iterator, AsyncIterator

from hanzoai.wire import Reply
from hanzoai.usage import refusal
from hanzoai.answer import Fault, value
from hanzoai.zoo_async import AsyncZoo as AsyncZoo
from hanzoai.zoo_fleet import (
    FleetOut,
    FleetOpts,
    FleetAlert,
    AgentReport,
    FleetSummary,
    AgentDeleteOut,
    AgentHeartbeat,
    ScientistScope,
    ScientistSource,
    AgentHeartbeatIn,
    AgentHeartbeatOut,
    ScientistDeclaration,
    digest,
    agent_id as validate_agent_id,
    heartbeat_body,
    publication_body,
    reviewed_subject,
    publication_matches,
)
from hanzoai.zoo_index import IndexOut, IndexOpts, QueueEntry, IndexRecord, ActivityWorker, ScientificAttribution
from hanzoai.zoo_types import (
    SPECIES,
    ZOO_STREAM_EVENTS,
    ZooRun,
    RunsOut,
    ChainOut,
    LeaseOut,
    ZooModel,
    HealthOut,
    ModelsOut,
    AuditCheck,
    CommonsOut,
    GateStatus,
    MemoryBank,
    PoAIAnchor,
    UpdatesOut,
    ZooDataset,
    DatasetsOut,
    FamiliesOut,
    OverviewOut,
    WeightAudit,
    FederatedOut,
    StatusUpdate,
    FamilySummary,
    FormatVariant,
    PostUpdateOut,
    MemoryBanksOut,
    ModelDetailOut,
    UpstreamStatus,
    WeightAuditOut,
    ZooStreamEvent,
    CommonsArtifact,
    FamilyDetailOut,
    FamilyReadiness,
    GenerationLease,
    HealthUpstreams,
    ReleaseIndexOut,
    GenerationRecord,
    ReleaseIndexEntry,
    ReleaseIndexGroup,
    WeightAuditChecks,
    GenerationDetailOut,
    ReleaseIndexSummary,
    GlobalSpeciesSummary,
)
from hanzoai.zoo_native import NativeZoo, ZooZapEvent, ZooReplayOut, ZooRealtimeConfig, _has_credentials
from hanzoai.zoo_records import (
    JobLink,
    Revision,
    RevisionIn,
    ZooHomeOut,
    ZooRealtime,
    RevisionsOut,
    BenchmarkScore,
    ModelTelemetry,
    PostUpdateBody,
    PublishedClaim,
    ZooSpecimenOut,
    ZooUpdateEntry,
    ZooAncestorsOut,
    ZooGateUpdateIn,
    ZooUpdatePostIn,
    PostUpdateFields,
    PublicationState,
    ZooDescendantsOut,
    ZooGenerationsOut,
    ZooPublishClaimIn,
    ZooStatusUpdateIn,
    ZooPublishUpdateIn,
    ZooRealtimeSubjects,
    UpdateGenerationBody,
)
from hanzoai.zoo_portfolio import DashboardOut, ZooGenerationDetailOut
from hanzoai.zoo_release_types import AuditCheckBody, RecordAuditBody, AuditDeclaration, ConfirmAuditBody

if TYPE_CHECKING:
    from hanzoai.client import Client

__all__ = [
    "AgentDeleteOut",
    "AgentHeartbeat",
    "AgentHeartbeatIn",
    "AgentHeartbeatOut",
    "FleetAlert",
    "FleetOpts",
    "FleetOut",
    "FleetSummary",
    "AgentReport",
    "ScientistScope",
    "ScientistSource",
    "ScientistDeclaration",
    "JobLink",
    "PublicationState",
    "PublishedClaim",
    "ZooPublishClaimIn",
    "ZooPublishUpdateIn",
    "IndexOpts",
    "IndexOut",
    "IndexRecord",
    "ScientificAttribution",
    "QueueEntry",
    "ActivityWorker",
    "UpdateGenerationBody",
    "PostUpdateBody",
    "ZooHomeOut",
    "ZooRealtime",
    "ZooZapEvent",
    "ZooReplayOut",
    "ZooRealtimeConfig",
    "ModelTelemetry",
    "BenchmarkScore",
    "ZooRealtimeSubjects",
    "DashboardOut",
    "ZooGenerationsOut",
    "ZooGenerationDetailOut",
    "ZooSpecimenOut",
    "ZooAncestorsOut",
    "ZooDescendantsOut",
    "ZooUpdatePostIn",
    "ZooUpdateEntry",
    "ZooStatusUpdateIn",
    "ZooGateUpdateIn",
    "Revision",
    "RevisionIn",
    "RevisionsOut",
    "SPECIES",
    "ZOO_STREAM_EVENTS",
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
    "AuditDeclaration",
    "AuditCheckBody",
    "RecordAuditBody",
    "ConfirmAuditBody",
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
    "PoAIAnchor",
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
    if not seg.strip() or seg in (".", ".."):
        raise ValueError("Expected a Zoo identifier")
    return quote(seg, safe="")


def _object(body: Any) -> Mapping[str, Any]:
    if not isinstance(body, Mapping) or not body:
        raise Fault(502, "invalid_response", "Expected a Zoo JSON record")
    return body


# ── Sync & Async Zoo clients ─────────────────────────────────────────────────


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


class Zoo(NativeZoo):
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
            return _object(self.client.read(method, path, query=cleaned or None, body=body))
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
        return _object(value(reply))

    def _open_stream(self, path: str, query: Mapping[str, Any]) -> Any:
        cleaned = _clean_query(query)
        url = self.client.base + path + (("?" + urlencode(cleaned)) if cleaned else "")
        headers: Dict[str, str] = {"Accept": "text/event-stream"}
        authed = _has_credentials(self.client)
        if authed:
            headers["Authorization"] = "Bearer " + self.client.credential.token()

        def _req(hdrs: Dict[str, str]) -> Any:
            return self.client.rest_client.pool_manager.request(
                "GET",
                url,
                headers=hdrs,
                preload_content=False,
                redirect=False,
            )

        resp = _req(headers)
        if resp.status == 401 and authed:
            resp.close()
            resp.release_conn()
            self.client.credential.invalidate()
            headers["Authorization"] = "Bearer " + self.client.credential.token()
            resp = _req(headers)

        if not 200 <= resp.status <= 299:
            raw = resp.read()
            resp.release_conn()
            text_body = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw or "")
            parsed: Any = text_body
            if text_body:
                try:
                    parsed = json.loads(text_body)
                except ValueError:
                    parsed = text_body
            req_id = resp.headers.get("x-request-id", "") if hasattr(resp, "headers") else ""
            reply = Reply(status=resp.status, body=parsed, request=req_id)
            stop = refusal(reply)
            if stop:
                raise stop
            detail = (
                parsed.get("detail") or parsed.get("message") or f"HTTP {resp.status}"
                if isinstance(parsed, dict)
                else (text_body or f"HTTP {resp.status}")
            )
            code = (parsed.get("code") or parsed.get("error") or "") if isinstance(parsed, dict) else ""
            raise Fault(resp.status, code=code, reason=detail, request=req_id)
        if resp.headers.get("Content-Type", "").split(";")[0].strip().lower() != "text/event-stream":
            resp.close()
            resp.release_conn()
            raise Fault(502, "invalid_response", "Expected a Zoo event stream")
        return resp

    def home(self, *, org: str | None = None, include_private: bool | None = None) -> ZooHomeOut:
        return ZooHomeOut.model_validate(
            self._call("GET", "/v1/zoo", query={"org": org, "include_private": include_private})
        )

    def portfolio(self, *, org: str | None = None, include_private: bool | None = None) -> DashboardOut:
        return DashboardOut.model_validate(
            self._call("GET", "/v1/zoo/portfolio", query={"org": org, "include_private": include_private})
        )

    def generations(self, *, org: str | None = None, include_private: bool | None = None) -> ZooGenerationsOut:
        return ZooGenerationsOut.model_validate(
            self._call("GET", "/v1/zoo/generations", query={"org": org, "include_private": include_private})
        )

    def generation_detail(
        self, gen: str, *, org: str | None = None, include_private: bool | None = None
    ) -> ZooGenerationDetailOut:
        return ZooGenerationDetailOut.model_validate(
            self._call(
                "GET", f"/v1/zoo/generations/{_encode_seg(gen)}", query={"org": org, "include_private": include_private}
            )
        )

    def specimen(self, id: str, *, org: str | None = None, include_private: bool | None = None) -> ZooSpecimenOut:
        return ZooSpecimenOut.model_validate(
            self._call(
                "GET", f"/v1/zoo/specimens/{_encode_seg(id)}", query={"org": org, "include_private": include_private}
            )
        )

    def ancestors(self, id: str, *, org: str | None = None, include_private: bool | None = None) -> ZooAncestorsOut:
        return ZooAncestorsOut.model_validate(
            self._call(
                "GET",
                f"/v1/zoo/specimens/{_encode_seg(id)}/ancestors",
                query={"org": org, "include_private": include_private},
            )
        )

    def descendants(
        self, id: str, *, relation: str | None = None, org: str | None = None, include_private: bool | None = None
    ) -> ZooDescendantsOut:
        return ZooDescendantsOut.model_validate(
            self._call(
                "GET",
                f"/v1/zoo/specimens/{_encode_seg(id)}/descendants",
                query={"relation": relation, "org": org, "include_private": include_private},
            )
        )

    def gates(self, id: str, *, org: str | None = None, include_private: bool | None = None) -> ModelDetailOut:
        return ModelDetailOut.read(
            self._call(
                "GET", f"/v1/zoo/models/{_encode_seg(id)}/gates", query={"org": org, "include_private": include_private}
            )
        )

    def update_model(self, id: str, body: ZooStatusUpdateIn) -> ModelDetailOut:
        return ModelDetailOut.read(self._call("POST", f"/v1/zoo/models/{_encode_seg(id)}/status", body=body))

    def update_gate(self, id: str, body: ZooGateUpdateIn) -> ModelDetailOut:
        return ModelDetailOut.read(self._call("POST", f"/v1/zoo/models/{_encode_seg(id)}/gates", body=body))

    def publication_eligibility(self, id: str) -> str:
        """Read the paired release digest currently eligible for editorial review."""
        subject = reviewed_subject(self.model(id, include_private=True), id)
        if not subject:
            raise ValueError("No current private approval for this paired release")
        return subject

    def publish(self, id: str, body: ZooPublishUpdateIn) -> ModelDetailOut:
        """Publish an explicit decision on reviewed evidence for the exact release digest."""
        request = publication_body(body)
        if self.publication_eligibility(id) != request["subject_digest"]:
            raise ValueError("Release changed since review")
        result = ModelDetailOut.read(self._call("POST", f"/v1/zoo/models/{_encode_seg(id)}/publish", body=request))
        if not publication_matches(result, id, request):
            raise Fault(502, "invalid_response", "Zoo publication mismatch. Read the model before retrying")
        return result

    def retract(self, id: str, claim_id: str) -> ModelDetailOut:
        """Withdraw one claim. Pass 'all' explicitly to withdraw the publication."""
        if claim_id != "all" and digest(claim_id) != claim_id:
            raise ValueError("Invalid Zoo claim ID")
        path = f"/v1/zoo/models/{_encode_seg(id)}/publish/{_encode_seg(claim_id)}"
        result = ModelDetailOut.read(self._call("DELETE", path))
        if (
            result.visibility != "private_included"
            or result.model.id != id.lower()
            or (result.model.publication and result.model.publication.subject_digest)
            or (
                result.model.publication
                and any(claim_id in ("all", c.id) for c in result.model.publication.published_claims)
            )
        ):
            raise Fault(502, "invalid_response", "Invalid Zoo withdrawal acknowledgement")
        return result

    def create_update(self, body: ZooUpdatePostIn) -> ZooUpdateEntry:
        return ZooUpdateEntry.model_validate(
            self._call("POST", "/v1/zoo/updates", body={"visibility": "private", **body})
        )

    def revisions(self, *, model: str | None = None, page: int | None = None, org: str | None = None) -> RevisionsOut:
        return RevisionsOut.model_validate(
            self._call("GET", "/v1/zoo/revisions", query={"model": model, "page": page, "org": org})
        )

    def add_revision(self, body: RevisionIn) -> Revision:
        return Revision.model_validate(self._call("POST", "/v1/zoo/revisions", body={**body, "visibility": "private"}))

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
        result = FamilyDetailOut.read(
            self._call(
                "GET",
                f"/v1/zoo/families/{_encode_seg(family)}",
                query={"org": org, "include_private": include_private},
            )
        )
        if result.visibility != ("private_included" if include_private is True else "public"):
            raise Fault(502, "invalid_response", "Unexpected Zoo research scope")
        return result

    def generation(
        self,
        family: str,
        gen: str,
        *,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
        track: Optional[str] = None,
    ) -> GenerationDetailOut:
        result = GenerationDetailOut.read(
            self._call(
                "GET",
                f"/v1/zoo/families/{_encode_seg(family)}/generations/{_encode_seg(gen)}",
                query={"org": org, "include_private": include_private, "track": track},
            )
        )
        if result.visibility != ("private_included" if include_private is True else "public"):
            raise Fault(502, "invalid_response", "Unexpected Zoo research scope")
        return result

    def update_generation(
        self,
        family: str,
        gen: str,
        body: Optional[UpdateGenerationBody] = None,
        **fields: Unpack[UpdateGenerationBody],
    ) -> GenerationDetailOut:
        payload = {**(dict(body) if body else {}), **fields}
        result = GenerationDetailOut.read(
            self._call(
                "PUT",
                f"/v1/zoo/families/{_encode_seg(family)}/generations/{_encode_seg(gen)}",
                body=payload,
            )
        )
        if result.visibility != "private_included":
            raise Fault(502, "invalid_response", "Unexpected Zoo research scope")
        return result

    def post_update(
        self,
        family: str,
        gen: str,
        body: Optional[PostUpdateBody] = None,
        **fields: Unpack[PostUpdateFields],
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
        confirmed: bool | str | None = None,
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
        body: Optional[RecordAuditBody] = None,
        **fields: Unpack[RecordAuditBody],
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
        body: Optional[ConfirmAuditBody] = None,
        **fields: Unpack[ConfirmAuditBody],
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
        tier: Optional[str] = None,
        status: Optional[str] = None,
        q: Optional[str] = None,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
    ) -> ModelsOut:
        return ModelsOut.read(
            self._call(
                "GET",
                "/v1/zoo/models",
                query={
                    "family": family,
                    "tier": tier,
                    "status": status,
                    "q": q,
                    "org": org,
                    "include_private": include_private,
                },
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

    def _index(self, path: str, query: Mapping[str, Any]) -> IndexOut:
        raw = self._call("GET", "/v1/zoo/" + path, query=query)
        private_fields = {
            "agents",
            "alerts",
            "leases",
            "summary",
            "project",
            "scientists",
            "scientist_source",
            "scientist_scope",
        }
        if private_fields.intersection(raw):
            raise Fault(502, "invalid_response", "Unexpected fleet data in Zoo index")
        result = IndexOut.model_validate(raw)
        for row in result.data:
            row.check_candidate(path)
        if result.visibility != ("private_included" if query.get("include_private") is True else "public"):
            raise Fault(502, "invalid_response", "Unexpected Zoo index scope")
        return result

    def hypotheses(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return self._index("hypotheses", opts)

    def experiments(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return self._index("experiments", opts)

    def evaluations(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return self._index("evaluations", opts)

    def benchmarks(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return self._index("benchmarks", opts)

    def papers(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return self._index("papers", opts)

    def claims(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return self._index("claims", opts)

    def replications(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return self._index("replications", opts)

    def fleet(self, **opts: Unpack[FleetOpts]) -> FleetOut:
        """Read private sessions. Opt into Science declarations and managed queue rows separately."""
        if "include_scientists" in opts and not isinstance(opts["include_scientists"], bool):
            raise ValueError("Expected a boolean include_scientists")
        result = FleetOut.model_validate(self._call("GET", "/v1/zoo/fleet", query=opts))
        try:
            result.check_scientists(opts.get("include_scientists", False))
        except ValueError:
            raise Fault(502, "invalid_response", "Unexpected private Science projection") from None
        for row in result.data:
            row.check_candidate("fleet")
        if (
            result.visibility != "private_included"
            or opts.get("include_private") is False
            or not result.generated_at
            or not result.org
            or (opts.get("org") and opts.get("org") != result.org)
            or (not opts.get("include_private") and result.total)
        ):
            raise Fault(502, "invalid_response", "Unexpected Zoo fleet projection")
        return result

    def heartbeat(self, body: AgentHeartbeatIn) -> AgentHeartbeatOut:
        """Report a private session declaration separately from managed execution."""
        request = heartbeat_body(body)
        result = AgentHeartbeatOut.model_validate(self._call("POST", "/v1/zoo/agents/heartbeat", body=request))
        if result.agent.agent_id != request["agent_id"]:
            raise Fault(502, "invalid_response", "Invalid Zoo heartbeat acknowledgement")
        return result

    def delete_agent(self, agent_id: str, *, org: str | None = None) -> AgentDeleteOut:
        """Deregister the caller's session. Managed jobs continue independently."""
        path = "/v1/zoo/agents/" + _encode_seg(validate_agent_id(agent_id))
        result = AgentDeleteOut.model_validate(self._call("DELETE", path, query={"org": org}))
        if result.agent_id != agent_id:
            raise Fault(502, "invalid_response", "Invalid Zoo deletion acknowledgement")
        return result

    def optimizations(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return self._index("optimizations", opts)

    def releases(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return self._index("releases", opts)

    def receipts(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return self._index("receipts", opts)

    def network(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return self._index("network", opts)

    def contributions(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return self._index("contributions", opts)

    def challenges(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return self._index("challenges", opts)

    def verifications(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return self._index("verifications", opts)

    def rewards(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return self._index("rewards", opts)

    def artifacts(self, id: str, *, org: str | None = None, include_private: bool | None = None) -> IndexOut:
        return self._index(f"models/{_encode_seg(id)}/artifacts", {"org": org, "include_private": include_private})

    def lineage(self, id: str, *, org: str | None = None, include_private: bool | None = None) -> IndexOut:
        return self._index(f"models/{_encode_seg(id)}/lineage", {"org": org, "include_private": include_private})

    def runs(
        self,
        *,
        study: Optional[str] = None,
        system: Optional[str] = None,
        exact_model: Optional[bool] = None,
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
        result = RunsOut.read(
            self._call(
                "GET",
                "/v1/zoo/runs",
                query={
                    "study": study,
                    "exact_model": exact_model,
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
        if result.visibility != ("private_included" if include_private is True else "public"):
            raise Fault(502, "invalid_response", "Unexpected Zoo run scope")
        return result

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

    def stream(
        self,
        *,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
        species: Optional[str] = None,
        family: Optional[str] = None,
        mode: Optional[str] = None,
        chunk_size: int = 1024,
    ) -> Iterator[ZooStreamEvent]:
        """Event-driven SSE iterator over ``GET /v1/zoo/stream`` (zero polling)."""
        from hanzoai.stream import iter_sse

        resp = self._open_stream(
            "/v1/zoo/stream",
            {"org": org, "include_private": include_private, "species": species, "family": family, "mode": mode},
        )
        for ev in iter_sse(resp, chunk_size=chunk_size):
            yield ZooStreamEvent.from_sse(ev)

    async def astream(
        self,
        *,
        org: Optional[str] = None,
        include_private: Optional[bool] = None,
        species: Optional[str] = None,
        family: Optional[str] = None,
        mode: Optional[str] = None,
        chunk_size: int = 1024,
    ) -> AsyncIterator[ZooStreamEvent]:
        """Async event-driven SSE iterator over ``GET /v1/zoo/stream`` (zero polling)."""
        from hanzoai.stream import aiter_sse

        resp = await asyncio.to_thread(
            self._open_stream,
            "/v1/zoo/stream",
            {"org": org, "include_private": include_private, "species": species, "family": family, "mode": mode},
        )
        async for ev in aiter_sse(resp, chunk_size=chunk_size):
            yield ZooStreamEvent.from_sse(ev)

    def dashboard_url(self) -> str:
        """Dashboard for the configured API host, including self-hosted deployments."""
        return f"{self.client.base}/v1/zoo/dashboard"
