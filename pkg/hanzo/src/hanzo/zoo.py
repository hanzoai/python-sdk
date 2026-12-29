"""Hanzo Zoo. The Cloud client and this import use the same implementation."""

from typing import TYPE_CHECKING, Any

from hanzoai.zoo import (
    Zoo,
    JobLink,
    AsyncZoo,
    ChainOut,
    FleetOut,
    IndexOut,
    FleetOpts,
    IndexOpts,
    FleetAlert,
    PoAIAnchor,
    QueueEntry,
    AgentReport,
    IndexRecord,
    WeightAudit,
    ZooRealtime,
    ZooZapEvent,
    FleetSummary,
    ZooReplayOut,
    ActivityWorker,
    AgentDeleteOut,
    AgentHeartbeat,
    AuditCheckBody,
    BenchmarkScore,
    ModelTelemetry,
    PublishedClaim,
    GenerationLease,
    RecordAuditBody,
    ScientistSource,
    AgentHeartbeatIn,
    AuditDeclaration,
    ConfirmAuditBody,
    PublicationState,
    AgentHeartbeatOut,
    ZooPublishClaimIn,
    ZooRealtimeConfig,
    ZooPublishUpdateIn,
    ZooRealtimeSubjects,
    ScientistDeclaration,
    ScientificAttribution,
)

if TYPE_CHECKING:
    from hanzoai.client import Client as Client

__all__ = [
    "AgentDeleteOut",
    "AgentHeartbeat",
    "AgentHeartbeatIn",
    "AgentHeartbeatOut",
    "FleetAlert",
    "FleetOpts",
    "ZooRealtime",
    "ZooZapEvent",
    "ZooReplayOut",
    "ZooRealtimeConfig",
    "ModelTelemetry",
    "BenchmarkScore",
    "ZooRealtimeSubjects",
    "FleetOut",
    "FleetSummary",
    "AgentReport",
    "ScientistSource",
    "ScientistDeclaration",
    "JobLink",
    "PublicationState",
    "PublishedClaim",
    "ZooPublishClaimIn",
    "ZooPublishUpdateIn",
    "AsyncZoo",
    "ChainOut",
    "PoAIAnchor",
    "Client",
    "Zoo",
    "IndexOpts",
    "IndexOut",
    "IndexRecord",
    "ScientificAttribution",
    "QueueEntry",
    "ActivityWorker",
    "AuditCheckBody",
    "AuditDeclaration",
    "RecordAuditBody",
    "ConfirmAuditBody",
    "WeightAudit",
    "GenerationLease",
]


def __getattr__(name: str) -> Any:
    """Import the generated Cloud client only when a caller requests Client."""
    if name != "Client":
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from hanzoai.client import Client

    globals()[name] = Client
    return Client


def __dir__() -> list[str]:
    return sorted(set(__all__) | set(globals()))
