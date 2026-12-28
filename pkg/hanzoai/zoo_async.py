"""Asynchronous access to the same Zoo service held by the client."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Unpack, Mapping, Optional
from collections.abc import AsyncIterator

from hanzoai.zoo_fleet import FleetOut, FleetOpts, AgentDeleteOut, AgentHeartbeatIn, AgentHeartbeatOut
from hanzoai.zoo_index import IndexOut, IndexOpts
from hanzoai.zoo_types import (
    RunsOut,
    ChainOut,
    LeaseOut,
    HealthOut,
    ModelsOut,
    CommonsOut,
    MemoryBank,
    UpdatesOut,
    DatasetsOut,
    FamiliesOut,
    OverviewOut,
    FederatedOut,
    PostUpdateOut,
    MemoryBanksOut,
    ModelDetailOut,
    WeightAuditOut,
    ZooStreamEvent,
    CommonsArtifact,
    FamilyDetailOut,
    ReleaseIndexOut,
    GenerationDetailOut,
)
from hanzoai.zoo_native import ZooZapEvent, ZooReplayOut, ZooRealtimeConfig
from hanzoai.zoo_records import (
    Revision,
    RevisionIn,
    ZooHomeOut,
    RevisionsOut,
    PostUpdateBody,
    ZooSpecimenOut,
    ZooUpdateEntry,
    ZooAncestorsOut,
    ZooGateUpdateIn,
    ZooUpdatePostIn,
    PostUpdateFields,
    ZooDescendantsOut,
    ZooGenerationsOut,
    ZooStatusUpdateIn,
    ZooPublishUpdateIn,
    UpdateGenerationBody,
)
from hanzoai.zoo_portfolio import DashboardOut, ZooGenerationDetailOut
from hanzoai.zoo_release_types import RecordAuditBody, ConfirmAuditBody

if TYPE_CHECKING:
    from hanzoai.client import Client


class AsyncZoo:
    """Async typed facade over :class:`Zoo` for ``asyncio`` callers."""

    def __init__(self, client: "Client") -> None:
        self._sync = client.zoo

    async def home(self, *, org: str | None = None, include_private: bool | None = None) -> ZooHomeOut:
        return await asyncio.to_thread(self._sync.home, org=org, include_private=include_private)

    async def portfolio(self, *, org: str | None = None, include_private: bool | None = None) -> DashboardOut:
        return await asyncio.to_thread(self._sync.portfolio, org=org, include_private=include_private)

    async def generations(self, *, org: str | None = None, include_private: bool | None = None) -> ZooGenerationsOut:
        return await asyncio.to_thread(self._sync.generations, org=org, include_private=include_private)

    async def generation_detail(
        self, gen: str, *, org: str | None = None, include_private: bool | None = None
    ) -> ZooGenerationDetailOut:
        return await asyncio.to_thread(self._sync.generation_detail, gen, org=org, include_private=include_private)

    async def specimen(self, id: str, *, org: str | None = None, include_private: bool | None = None) -> ZooSpecimenOut:
        return await asyncio.to_thread(self._sync.specimen, id, org=org, include_private=include_private)

    async def ancestors(
        self, id: str, *, org: str | None = None, include_private: bool | None = None
    ) -> ZooAncestorsOut:
        return await asyncio.to_thread(self._sync.ancestors, id, org=org, include_private=include_private)

    async def descendants(
        self, id: str, *, relation: str | None = None, org: str | None = None, include_private: bool | None = None
    ) -> ZooDescendantsOut:
        return await asyncio.to_thread(
            self._sync.descendants, id, relation=relation, org=org, include_private=include_private
        )

    async def gates(self, id: str, *, org: str | None = None, include_private: bool | None = None) -> ModelDetailOut:
        return await asyncio.to_thread(self._sync.gates, id, org=org, include_private=include_private)

    async def update_model(self, id: str, body: ZooStatusUpdateIn) -> ModelDetailOut:
        return await asyncio.to_thread(self._sync.update_model, id, body)

    async def update_gate(self, id: str, body: ZooGateUpdateIn) -> ModelDetailOut:
        return await asyncio.to_thread(self._sync.update_gate, id, body)

    async def create_update(self, body: ZooUpdatePostIn) -> ZooUpdateEntry:
        return await asyncio.to_thread(self._sync.create_update, body)

    async def revisions(
        self, *, model: str | None = None, page: int | None = None, org: str | None = None
    ) -> RevisionsOut:
        return await asyncio.to_thread(self._sync.revisions, model=model, page=page, org=org)

    async def add_revision(self, body: RevisionIn) -> Revision:
        return await asyncio.to_thread(self._sync.add_revision, body)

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
        body: Optional[UpdateGenerationBody] = None,
        **fields: Unpack[UpdateGenerationBody],
    ) -> GenerationDetailOut:
        return await asyncio.to_thread(lambda: self._sync.update_generation(family, gen, body, **fields))

    async def post_update(
        self,
        family: str,
        gen: str,
        body: Optional[PostUpdateBody] = None,
        **fields: Unpack[PostUpdateFields],
    ) -> PostUpdateOut:
        return await asyncio.to_thread(lambda: self._sync.post_update(family, gen, body, **fields))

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
        body: Optional[RecordAuditBody] = None,
        **fields: Unpack[RecordAuditBody],
    ) -> WeightAuditOut:
        return await asyncio.to_thread(lambda: self._sync.record_audit(family, gen, body, **fields))

    async def confirm_audit(
        self,
        family: str,
        gen: str,
        body: Optional[ConfirmAuditBody] = None,
        **fields: Unpack[ConfirmAuditBody],
    ) -> WeightAuditOut:
        return await asyncio.to_thread(lambda: self._sync.confirm_audit(family, gen, body, **fields))

    async def updates(self, **kwargs: Any) -> UpdatesOut:
        return await asyncio.to_thread(self._sync.updates, **kwargs)

    async def models(self, **kwargs: Any) -> ModelsOut:
        return await asyncio.to_thread(self._sync.models, **kwargs)

    async def model(self, id: str, **kwargs: Any) -> ModelDetailOut:
        return await asyncio.to_thread(self._sync.model, id, **kwargs)

    async def hypotheses(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return await asyncio.to_thread(lambda: self._sync.hypotheses(**opts))

    async def experiments(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return await asyncio.to_thread(lambda: self._sync.experiments(**opts))

    async def evaluations(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return await asyncio.to_thread(lambda: self._sync.evaluations(**opts))

    async def benchmarks(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return await asyncio.to_thread(lambda: self._sync.benchmarks(**opts))

    async def papers(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return await asyncio.to_thread(lambda: self._sync.papers(**opts))

    async def claims(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return await asyncio.to_thread(lambda: self._sync.claims(**opts))

    async def replications(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return await asyncio.to_thread(lambda: self._sync.replications(**opts))

    async def fleet(self, **opts: Unpack[FleetOpts]) -> FleetOut:
        return await asyncio.to_thread(lambda: self._sync.fleet(**opts))

    async def heartbeat(self, body: AgentHeartbeatIn) -> AgentHeartbeatOut:
        return await asyncio.to_thread(self._sync.heartbeat, body)

    async def delete_agent(self, agent_id: str, *, org: str | None = None) -> AgentDeleteOut:
        return await asyncio.to_thread(self._sync.delete_agent, agent_id, org=org)

    async def publication_eligibility(self, id: str) -> str:
        return await asyncio.to_thread(self._sync.publication_eligibility, id)

    async def publish(self, id: str, body: ZooPublishUpdateIn) -> ModelDetailOut:
        return await asyncio.to_thread(self._sync.publish, id, body)

    async def retract(self, id: str, claim_id: str) -> ModelDetailOut:
        return await asyncio.to_thread(self._sync.retract, id, claim_id)

    async def optimizations(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return await asyncio.to_thread(lambda: self._sync.optimizations(**opts))

    async def releases(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return await asyncio.to_thread(lambda: self._sync.releases(**opts))

    async def receipts(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return await asyncio.to_thread(lambda: self._sync.receipts(**opts))

    async def network(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return await asyncio.to_thread(lambda: self._sync.network(**opts))

    async def contributions(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return await asyncio.to_thread(lambda: self._sync.contributions(**opts))

    async def challenges(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return await asyncio.to_thread(lambda: self._sync.challenges(**opts))

    async def verifications(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return await asyncio.to_thread(lambda: self._sync.verifications(**opts))

    async def rewards(self, **opts: Unpack[IndexOpts]) -> IndexOut:
        return await asyncio.to_thread(lambda: self._sync.rewards(**opts))

    async def artifacts(self, id: str, *, org: str | None = None, include_private: bool | None = None) -> IndexOut:
        return await asyncio.to_thread(self._sync.artifacts, id, org=org, include_private=include_private)

    async def lineage(self, id: str, *, org: str | None = None, include_private: bool | None = None) -> IndexOut:
        return await asyncio.to_thread(self._sync.lineage, id, org=org, include_private=include_private)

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

    async def stream_zap(self, **kwargs: Any) -> AsyncIterator[ZooZapEvent]:
        async for ev in self._sync.astream_zap(**kwargs):
            yield ev

    async def stream(self, **kwargs: Any) -> AsyncIterator[ZooStreamEvent]:
        async for ev in self._sync.astream(**kwargs):
            yield ev

    def dashboard_url(self) -> str:
        return self._sync.dashboard_url()
