"""`/v1/gpus` inventory and queue with Zoo/Science lineage and progress.

Runs are started through `client.science.runs` (:mod:`hanzoai.science`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional
from dataclasses import dataclass
from urllib.parse import quote

if TYPE_CHECKING:
    from hanzoai.client import Client

__all__ = ["GpuProgress", "GpuJob", "Gpus"]


def _seg(value: str, label: str = "id") -> str:
    s = value.strip()
    if not s:
        raise ValueError(f"{label} must be non-empty")
    return quote(s, safe="")


@dataclass(frozen=True)
class GpuProgress:
    """Live worker progress extracted from heartbeat details."""

    pct: Optional[float] = None
    step: Optional[int] = None
    total_steps: Optional[int] = None
    phase: str = ""
    message: str = ""
    metrics: Optional[Dict[str, Any]] = None

    @classmethod
    def from_dict(cls, raw: Any) -> Optional["GpuProgress"]:
        if not isinstance(raw, Mapping):
            return None
        pct = raw.get("pct")
        if pct is None:
            pct = raw.get("progress_pct", raw.get("percent"))
        step = raw.get("step")
        total_steps = raw.get("total_steps", raw.get("totalSteps", raw.get("max_steps")))
        phase = str(raw.get("phase") or raw.get("stage") or "")
        message = str(raw.get("message") or "")
        metrics = dict(raw["metrics"]) if isinstance(raw.get("metrics"), Mapping) else None
        if pct is None and step is None and total_steps is None and not phase and not message and metrics is None:
            return None
        return cls(
            pct=float(pct) if pct is not None else None,
            step=int(step) if step is not None else None,
            total_steps=int(total_steps) if total_steps is not None else None,
            phase=phase,
            message=message,
            metrics=metrics,
        )


@dataclass(frozen=True)
class GpuJob:
    """One GPU queue job row including Zoo/Science lineage and live progress."""

    id: str
    status: str = ""
    gpu: str = ""
    worker: str = ""
    type: str = ""
    label: str = ""
    zoo_family: str = ""
    species: str = ""
    study_id: str = ""
    experiment_id: str = ""
    hypothesis_id: str = ""
    lineage_id: str = ""
    science_run_id: str = ""
    progress: Optional[GpuProgress] = None
    raw: Optional[Dict[str, Any]] = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "GpuJob":
        progress = GpuProgress.from_dict(data.get("progress"))
        if progress is None:
            progress = GpuProgress.from_dict(
                {
                    "pct": data.get("progress_pct"),
                    "step": data.get("step"),
                    "total_steps": data.get("total_steps", data.get("totalSteps")),
                    "phase": data.get("stage") or data.get("phase"),
                }
            )
        return cls(
            id=str(data.get("id") or data.get("job_id") or ""),
            status=str(data.get("status") or data.get("state") or ""),
            gpu=str(data.get("gpu") or data.get("gpu_id") or ""),
            worker=str(data.get("worker") or data.get("worker_node") or data.get("workerNode") or ""),
            type=str(data.get("type") or data.get("activity_type") or ""),
            label=str(data.get("label") or ""),
            zoo_family=str(data.get("zoo_family") or data.get("zooFamily") or ""),
            species=str(data.get("species") or ""),
            study_id=str(data.get("study_id") or data.get("studyId") or ""),
            experiment_id=str(data.get("experiment_id") or data.get("experimentId") or ""),
            hypothesis_id=str(data.get("hypothesis_id") or data.get("hypothesisId") or ""),
            lineage_id=str(data.get("lineage_id") or data.get("lineageId") or ""),
            science_run_id=str(data.get("science_run_id") or data.get("scienceRunId") or ""),
            progress=progress,
            raw=dict(data),
        )


class Gpus:
    """Client for `/v1/gpus` inventory and queue."""

    def __init__(self, client: "Client") -> None:
        self._client = client

    def list(
        self,
        *,
        device_id: Optional[str] = None,
        backend: Optional[str] = None,
        idle: bool = False,
        min_memory_gb: Optional[int] = None,
    ) -> Dict[str, Any]:
        """List physical org GPUs (`GET /v1/gpus`)."""
        return self._client.read(
            "GET",
            "/v1/gpus",
            query={
                "device_id": device_id,
                "backend": backend,
                "idle": "true" if idle else None,
                "min_memory_gb": min_memory_gb,
            },
        )

    def get(self, gpu_id: str) -> Dict[str, Any]:
        """Fetch detailed status for one GPU (`GET /v1/gpus/{id}`)."""
        return self._client.read("GET", f"/v1/gpus/{_seg(gpu_id, 'gpu_id')}")

    def queue(
        self,
        *,
        gpu: Optional[str] = None,
        device_id: Optional[str] = None,
        status: Optional[str] = None,
        zoo_family: Optional[str] = None,
        study_id: Optional[str] = None,
        experiment_id: Optional[str] = None,
        lineage_id: Optional[str] = None,
    ) -> List[GpuJob]:
        """List GPU queue jobs with Zoo/Science lineage filters (`GET /v1/gpus/queue`)."""
        data = self._client.read(
            "GET",
            "/v1/gpus/queue",
            query={
                "gpu": gpu,
                "device_id": device_id,
                "status": status,
                "zoo_family": zoo_family.strip().lower() if zoo_family else None,
                "study_id": study_id,
                "experiment_id": experiment_id,
                "lineage_id": lineage_id,
            },
        )
        rows = data
        if isinstance(data, Mapping):
            rows = data.get("queue") or data.get("jobs") or data.get("data") or []
        return [GpuJob.from_dict(r) for r in rows if isinstance(r, Mapping)]

    def job(self, job_id: str) -> GpuJob:
        """Fetch one GPU queue job (`GET /v1/gpus/queue/{id}`)."""
        data = self._client.read("GET", f"/v1/gpus/queue/{_seg(job_id, 'job_id')}")
        payload = data.get("data") if isinstance(data, Mapping) and isinstance(data.get("data"), Mapping) else data
        return GpuJob.from_dict(payload if isinstance(payload, Mapping) else {})

    def cancel(self, job_id: str) -> Any:
        """Cancel a queued or running GPU job (`DELETE /v1/gpus/queue/{id}`)."""
        return self._client.read("DELETE", f"/v1/gpus/queue/{_seg(job_id, 'job_id')}")
