"""Read-only public contract checks against a running Cloud installation."""

import sys
import asyncio
from contextlib import closing

import hanzo.zoo

from hanzoai.token import Token
from hanzoai.answer import Fault
from hanzoai.zoo_types import ModelsOut
from hanzoai.zoo_records import ZooGateSpec
from hanzoai.zoo_portfolio import DashboardOut


class QualificationError(Exception):
    pass


def require(ok: object, reason: str) -> None:
    if not ok:
        raise QualificationError(reason)


def policy(specs: tuple[ZooGateSpec, ...] | None) -> tuple[ZooGateSpec, ...]:
    if not specs:
        raise ValueError("missing gate definitions")
    require(len({s.id for s in specs}) == len(specs), "duplicate gate definition")
    require(all(s.id and s.name and s.version and s.receipt_key for s in specs), "incomplete gate definition")
    return specs


def catalog(result: ModelsOut | DashboardOut) -> None:
    require(result.visibility == "public", "unexpected catalog scope")
    models = result.data or ()
    require(len(models) == result.total > 0, "incomplete catalog")
    require(len({model.id for model in models if model.id}) == result.total, "missing or duplicated model identity")
    for model in models:
        if model.id == "zen8" or model.family_slug == "zen8" or model.family == "Zen 8":
            marker = {
                "id": "zen8",
                "name": "Zen 8",
                "family": "Zen 8",
                "family_slug": "zen8",
                "generation": 8,
                "status": "private_research",
                "visibility": "private",
                "availability": "Private research",
            }
            require(all(model.raw.get(k) == v for k, v in marker.items()), "invalid research marker")
            allowed = set(marker) | {"evidence", "recent_runs", "listed", "certified", "radar", "benchmarks"}
            require(
                not (
                    model.raw.keys() - allowed
                    or model.listed
                    or model.certified
                    or model.recent_runs
                    or model.benchmarks
                )
                and all(v is None for v in model.raw["radar"].values())
                and all(v == 0 for v in model.raw["evidence"].values()),
                "restricted evidence in public models",
            )
        require(
            not (model.active_job_id or model.job_link or model.publication or model.blockers or model.notes),
            "internal model state in public scope",
        )


async def check_async(client: hanzo.zoo.Client) -> None:
    api = hanzo.zoo.AsyncZoo(client)
    page = await api.benchmarks(view="pareto", axis="memory", limit=1)
    require(page.visibility == "public" and len(page.data) <= 1, "invalid benchmark page")
    try:
        await api.fleet(include_private=True, history=True)
    except Fault as e:
        require(e.status in (401, 403), "unexpected fleet response")
    else:
        raise ValueError("anonymous fleet access")


def qualify(base: str) -> None:
    # Always opt out of ambient credentials, including when the developer is signed in.
    client = hanzo.zoo.Client(base=base, credential=Token("", ""))
    app = client.zoo
    require(isinstance(app, hanzo.zoo.Zoo), "wrong Zoo client binding")
    declarations = hanzo.zoo.ScientificAttribution.model_fields
    require(
        {"candidate_id", "agent_host", "agent_model", "agent_model_revision", "worker", "model"} <= declarations.keys(),
        "missing scientist attribution fields",
    )
    restricted = {
        "candidate_id",
        "agent_host",
        "agent_model_revision",
        "claimed_worker",
        "actor",
        "source",
        "autonomous",
    }
    require(not restricted.intersection(hanzo.zoo.AgentHeartbeatIn.__annotations__), "heartbeat authority mismatch")
    home = app.home()
    require(home.visibility == "public", "unexpected home scope")
    overview = app.overview()
    rt = home.realtime
    require(
        overview.visibility == "public" and home.stream_url == "/v1/zoo/stream" and rt == overview.realtime,
        "inconsistent Zoo event metadata",
    )
    if rt is not None:
        require(
            rt.protocol == "zap"
            and rt.endpoint == "/v1/zap"
            and rt.ws_endpoint == "/v1/ws"
            and rt.subjects.public
            and rt.subjects.private
            and rt.subjects.public != rt.subjects.private,
            "invalid Zoo event channels",
        )
    definitions = policy(home.gate_specs)
    families = app.families()
    require(families.visibility == "public" and len(families.data) == families.total > 0, "incomplete family index")
    require(
        families.summary.active_runs is None and all(f.readiness.active_runs is None for f in families.data),
        "public view must leave managed activity unknown",
    )
    require(
        families.summary.public_weights == sum(f.readiness.public_weights for f in families.data)
        and families.summary.certified_dual_12 == sum(f.readiness.certified_models for f in families.data),
        "inconsistent family totals",
    )
    releases = app.release_index()
    require(
        releases.visibility == "public"
        and releases.total == len(releases.data) == releases.summary.total_artifacts
        and not releases.summary.active_leases
        and not releases.summary.branch_tracks
        and not releases.summary.audited_artifacts,
        "invalid public release summary",
    )
    grouped = tuple(row for group in releases.by_lineage for row in group.entries)
    require(len(grouped) == releases.total, "inconsistent release grouping")
    for row in releases.data + grouped:
        audit = row.audit
        require(
            row.visibility == "public"
            and row.generation != "zen8"
            and not row.lease
            and not row.leases
            and audit.visibility == "public"
            and not audit.reported
            and not audit.confirmed
            and not audit.evidence_digest
            and not audit.confirmed_by
            and not audit.updated_by
            and audit.hf_revision,
            "invalid public release record",
        )
    generations = app.generations()
    require(generations.visibility == "public", "unexpected generation scope")
    core = {g.id: g for g in generations.core or ()}
    for number in range(1, 9):
        gen = core.get(f"zen{number}")
        require(gen and gen.generation == number, "missing core generation")
    held = core["zen8"]
    require(
        held.status == "private_research" and not held.models_total and not held.blockers,
        "invalid private projection",
    )

    models = app.models()
    catalog(models)
    board = app.portfolio()
    catalog(board)
    require(not board.project_models, "project revisions in public portfolio")
    require(policy(board.gate_specs) == definitions, "portfolio gate policy mismatch")
    model = next((m for m in models.data if m.formats), None)
    if model is None:
        raise ValueError("missing format evidence")
    evidence = app.gates(model.id)
    require(evidence.visibility == "public" and evidence.model.id == model.id, "gate response identity mismatch")
    require(policy(evidence.gate_specs) == definitions, "gate policy mismatch")
    for artifact in evidence.model.formats:
        results = artifact.gates or ()
        require(all(not g.receipt_ref and not g.run_id for g in results), "private gate evidence in public scope")
        if artifact.certified:
            passed = {g.gate for g in results if g.status == "pass" and g.verified}
            require(all(g.id in passed for g in definitions if g.required), "missing gate proof")

    runs = app.runs(limit=1)
    require(runs.visibility == "public" and len(runs.data) <= 1 and runs.sources, "invalid run page")
    require(all(r.attribution is None for r in runs.data), "private attribution in public runs")
    for page in (
        app.experiments(limit=1),
        app.evaluations(limit=1),
        app.benchmarks(limit=1),
        app.releases(limit=1),
        app.receipts(limit=1),
        app.lineage(model.id),
        app.artifacts(model.id),
    ):
        require(page.visibility == "public" and page.total >= len(page.data), "incomplete public index")
    try:
        app.generation("zen", "zen7", track="branch", include_private=True)
    except Fault as e:
        require(e.status in (401, 403), "unexpected private branch response")
    else:
        raise ValueError("anonymous private branch access")
    try:
        app.publication_eligibility(model.id)
    except Fault as e:
        require(e.status in (401, 403), "unexpected private release response")
    else:
        raise ValueError("anonymous publication approval access")
    try:
        app.fleet()
    except Fault as e:
        require(e.status in (401, 403), "unexpected private report response")
    else:
        raise ValueError("anonymous agent report access")
    for load in (app.runs, app.experiments, app.fleet, app.release_index):
        try:
            load(include_private=True)
        except Fault as e:
            require(e.status in (401, 403), "unexpected private response")
        else:
            raise ValueError("anonymous private access")
    asyncio.run(check_async(client))

    with closing(app.stream()) as stream:
        first = next(stream)
        require(first.event == "snapshot", "missing SSE snapshot")
        require(first.data["visibility"] == "public", "unexpected SSE scope")
    health = app.health()
    print(
        "Zoo public reads and private denials passed",
        {
            "catalog": models.total,
            "portfolio": board.total,
            "gates": len(definitions),
            "runs": runs.total,
            "healthy": health.ok,
        },
    )
    require(health.ok and health.subsystem == "zoo", "Zoo unhealthy")


if __name__ == "__main__":
    try:
        qualify(sys.argv[1] if len(sys.argv) > 1 else "https://api.hanzo.ai")
    except QualificationError as exc:
        sys.exit(f"Zoo qualification failed ({exc})")
    except Exception as exc:
        sys.exit(f"Zoo qualification failed ({getattr(exc, 'status', type(exc).__name__)})")
