"""Portfolio and generation envelopes reuse the same model reader as /models."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, field_validator

from hanzoai.zoo_types import ZooModel
from hanzoai.zoo_records import (
    Activity,
    ZooGateSpec,
    ProjectModel,
    SourceReport,
    ZooUpdateEntry,
    DashboardFamily,
    ZooGenerationSummary,
)


class _ModelList(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)

    @field_validator("models", "data", mode="before", check_fields=False)
    @classmethod
    def _models(cls, values: object) -> list[ZooModel]:
        if not isinstance(values, list) or any(not isinstance(v, dict) or not v.get("id") for v in values):
            raise ValueError("Expected a list of Zoo model records")
        return [ZooModel.read(v) for v in values]


class ZooGenerationDetailOut(_ModelList):
    visibility: str
    generation: ZooGenerationSummary
    models: tuple[ZooModel, ...] | None
    updates: tuple[ZooUpdateEntry, ...] | None = None


class DashboardOut(_ModelList):
    gate_specs: tuple[ZooGateSpec, ...] | None
    project_models: tuple[ProjectModel, ...] | None = None
    activity: Activity | None = None
    visibility: str
    as_of: str
    sources: SourceReport
    families: tuple[DashboardFamily, ...] | None
    data: tuple[ZooModel, ...] | None
    total: int
    runs_total: int
    unassigned_runs: int
