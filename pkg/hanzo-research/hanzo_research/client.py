"""`Research`: every route hanzo-inc/cloud `apps/research` serves at `/v1/research`.

Two planes on one client. The RECORD plane names what a number needs to be believed:
benchmarks (the task), runs (the execution, its completion derived by the server),
studies (the question) and papers (the writing that cites runs). The EXPERIMENT plane is
the older stream of one measured number per id plus its attempts and diary artifacts; the
`experiment()` handle files to it.

Everything a caller writes lands private, under the caller's org, in the token's project.
Visibility (private, org, public) and the training and commons consents are a separate
call, `grant`. Records are versioned and append-only: a correction is a new version under
the same id (`revise`), a withdrawal is a version marked retracted (`retract`), and every
earlier version stays retained.
"""

from __future__ import annotations

import base64
import hashlib
import time
from typing import Any, Mapping, Sequence, TypeVar, Callable, Iterable

from . import wire, canonical, provenance
from .wire import (
    Ack,
    Run,
    Link,
    Batch,
    Paper,
    Study,
    Record,
    Source,
    Stored,
    Totals,
    Listing,
    Summary,
    Artifact,
    Evidence,
    Benchmark,
    Comparison,
    key,
    dump,
)
from .errors import Error, Invalid, Missing
from .transport import Transport

__all__ = ["Research", "Experiment", "DEFAULT_LIBS"]

DEFAULT_LIBS = [
    "hanzo-kernel",
    "hanzo-ml",
    "hanzo-engine",
    "hanzo-research",
    "enso-bench",
    "datasets",
    "huggingface-hub",
    "torch",
    "transformers",
]
VERDICTS = ("proven", "refuted", "inconclusive")

R = TypeVar("R", Benchmark, Run, Study, Paper)
# the batch key, and route, of each record kind
_KEYS: dict[type, str] = {Benchmark: "benchmarks", Run: "runs", Study: "studies", Paper: "papers"}


class Research:
    """A research client. Base URL, credential, project and acting org come from the environment
    by default (`RESEARCH_BASE`, `HANZO_API_KEY` else `hanzo auth token`, `RESEARCH_PROJECT`,
    `HANZO_ORG_ID`); `org` and `project` send `X-Org-Id` and `X-Project-Id` for IAM/server
    authorization. `repo` is the checkout whose git state stamps the experiment plane
    (default: the git toplevel of the working directory).
    """

    def __init__(
        self,
        base: str | None = None,
        api_key: str | None = None,
        project: str | None = None,
        repo: str | None = None,
        libs: list[str] | None = None,
        timeout: float = 120.0,
        org: str | None = None,
        transport: Transport | None = None,
    ):
        self.http = transport or Transport(base, api_key, org, project, timeout)
        self.repo = repo or provenance.find_repo()
        self.libs = libs if libs is not None else DEFAULT_LIBS
        self._git: dict[str, Any] | None = None

    @property
    def base(self) -> str:
        return self.http.base

    @property
    def project(self) -> str:
        return self.http.project

    @property
    def org(self) -> str | None:
        return self.http.org

    @property
    def arena(self) -> Any:
        """The `/v1/benchmark` arena on this client's credential and org."""
        from .benchmark import Arena

        return Arena(transport=self.http)

    def url(self, run_id: str, org: str | None = None) -> str:
        """The address that reads one run of an org's public runs, with no credential: a claim's source."""
        from urllib.parse import quote

        org = org or self.org
        if not org:
            raise ValueError("no org to read the run from: pass org=")
        return f"{self.base}/v1/research/runs?org={quote(org, safe='')}&id={quote(run_id, safe='')}"

    # ── record plane: writes ─────────────────────────────────────────────────────

    def record(
        self,
        benchmarks: Iterable[Benchmark | Mapping[str, Any]] = (),
        runs: Iterable[Run | Mapping[str, Any]] = (),
        studies: Iterable[Study | Mapping[str, Any]] = (),
        papers: Iterable[Paper | Mapping[str, Any]] = (),
    ) -> dict[str, Batch]:
        """File records: one write a non-empty kind, at most 20,000 records each, benchmarks and
        studies before the runs that name them and papers last. The answers by kind; nothing
        given sends nothing. A `Run` (or any record) is sent with every field, a mapping as given.
        """
        return self._write({"benchmarks": benchmarks, "studies": studies, "runs": runs, "papers": papers})

    def record_run(
        self,
        run: Run | Mapping[str, Any],
        *,
        evidence_refs: Sequence[str] | None = None,
    ) -> Batch:
        """File a single run at `POST /v1/research/runs`, optionally attaching `evidence_refs`."""
        payload = dict(dump(run))
        if evidence_refs is not None:
            payload["evidence_refs"] = [str(ref) for ref in evidence_refs]
        return self._write({"runs": [payload]})["runs"]

    def register_expected_runs(
        self,
        study_id: str,
        expected_runs: Sequence[Mapping[str, Any]],
        *,
        project: str | None = None,
    ) -> dict[str, Any]:
        """Register the expected run matrix for a study upfront (`POST /v1/research/studies/{id}/expected-runs`)."""
        from urllib.parse import quote

        if not study_id:
            raise ValueError("study_id must be non-empty")
        body: dict[str, Any] = {
            "study_id": study_id,
            "expected_runs": [dict(r) for r in expected_runs],
            "project": project or self.project,
        }
        return self.http.post(f"/v1/research/studies/{quote(study_id, safe='')}/expected-runs", body)

    def _write(self, batches: Mapping[str, Iterable[Any]]) -> dict[str, Batch]:
        out = {}
        for key, rows in batches.items():
            body = [dump(r) for r in rows]
            if body:
                batch = Batch.load(self.http.post(f"/v1/research/{key}", {key: body}))
                self._filed(batch.project, key)
                out[key] = batch
        return out

    def _filed(self, project: str, what: str) -> None:
        # the crate's `filed`: the server files under the credential's project, whatever was asked
        if wire.scope(project) != self.project:
            raise Error(f"{what} were committed under project {project}, not {self.project}")

    def _again(self, rec: Any, revision: str) -> Batch:
        """File `rec` as its next version, marked `revision`, in the project it lives in."""
        if rec.project and wire.scope(rec.project) != self.project:
            raise Invalid(f"{rec.id} is in project {rec.project}; this client files under {self.project}")
        rec.revision = revision
        key = _KEYS[type(rec)]
        batch = self._write({key: [rec]})[key]
        if batch.recorded == 0:
            raise Invalid(f"the server already holds this version of {rec.id}: nothing was filed")
        if isinstance(rec, Run) and (rec.visibility not in ("", "private") or rec.trainable or rec.publishable):
            # a new version lands private; the run's grants carry over to it
            self.grant(rec.id, visibility=rec.visibility or None, trainable=rec.trainable, publishable=rec.publishable)
        return batch

    def revise(self, record: R, notes: str | None = None) -> Batch:
        """File a correction: the record's next version, marked corrected, keeping the run's grants.

        A record read from this client's project (`get_run`) or built here; one from another
        project is refused, since the server would file the version beside it, not over it.
        """
        if notes is not None and isinstance(record, Run):
            record.notes = notes
        return self._again(record, "corrected")

    def retract(self, record: str | R, why: str) -> Batch:
        """Withdraw a record: its next version, marked retracted. A run id reads its canonical run first.

        A retracted latest version takes the id out of every listing; the earlier versions stay
        retained. `why` becomes the version's notes for a run (the only kind with notes).
        """
        if not why.strip():
            raise Invalid("a retraction says why")
        rec: Any = self.get_run(record) if isinstance(record, str) else record
        if isinstance(rec, Run):
            rec.notes = why
        return self._again(rec, "retracted")

    def grant(
        self,
        id: str | None = None,
        *,
        sha256: str | None = None,
        visibility: str | None = None,
        trainable: bool | None = None,
        publishable: bool | None = None,
        project: str | None = None,
    ) -> int:
        """Set a run's visibility (private, org, public) and consents, or an artifact's visibility.

        Lands on every retained version of the id. `None` leaves a field as it is. Returns how
        many records it moved; none is `Missing`.
        """
        body: dict[str, Any] = {"project": project or self.project}
        if sha256:
            body["sha256"] = sha256
        else:
            body["id"] = id
        for k, v in (("visibility", visibility), ("trainable", trainable), ("publishable", publishable)):
            if v is not None:
                body[k] = v
        return int(self.http.post("/v1/research/grants", body).get("updated", 0))

    # ── record plane: reads ──────────────────────────────────────────────────────

    def benchmarks(
        self, id: str | None = None, project: str | None = None, limit: int | None = None
    ) -> list[Benchmark]:
        """Canonical benchmark definitions of the org (`project` narrows; empty reads every project)."""
        _check_limit(limit)
        out = self.http.get("/v1/research/benchmarks", {"id": id, "project": project, "limit": limit})
        return _cap([Benchmark.load(x) for x in out.get("data") or []], limit)

    def get_benchmark(self, id: str, project: str | None = None) -> Benchmark:
        """One benchmark's canonical version in a project (default this client's), or `Missing`."""
        return _one(self.benchmarks(id=id, project=project or self.project), "benchmark", id)

    def runs(
        self,
        id: str | None = None,
        key: str | None = None,
        benchmark: str | None = None,
        system: str | None = None,
        study: str | None = None,
        completion: str | None = None,
        since: str | None = None,
        until: str | None = None,
        project: str | None = None,
        org: str | None = None,
        limit: int | None = None,
    ) -> Listing:
        """Canonical runs, with the completion census and the fields runs leave unstated.

        Without `org`, the caller's own org, private runs included. With `org`, that org's
        PUBLIC runs, read with no credential: the server answers `?org=` only to a caller
        that names no org of its own. `key` narrows to one measurement identity (`key(run)`);
        `since`/`until` bound `when` (RFC 3339).
        """
        _check_limit(limit)
        q = {
            "id": id,
            "key": key,
            "benchmark": benchmark,
            "system": system,
            "study": study,
            "completion": completion,
            "since": since,
            "until": until,
            "project": project,
            "org": org,
            "limit": limit,
        }
        out = Listing.load(self.http.get("/v1/research/runs", q, auth=not org))
        out.data = _cap([Run.load(x) for x in out.data], limit)
        return out

    def get_run(self, id: str, org: str | None = None, project: str | None = None) -> Run:
        """One run's canonical version, or `Missing`: in a project of your org (default this
        client's; an id is unique only within a project), or with `org`, of that org's public runs."""
        project = project or (None if org else self.project)
        return _one(self.runs(id=id, org=org, project=project).data, "run", id)

    def measure(
        self,
        identity: Run | Mapping[str, Any],
        fn: Callable[[], Run | Mapping[str, Any]],
        force: bool = False,
    ) -> Run:
        """The run that measures `identity`: the org's complete one when it holds it, else `fn`'s.

        `identity` is the run before it is measured: its id, its benchmark and whichever of
        `IDENTITY` fix the measurement. Unless `force`, the org's runs are asked for a complete
        one under `key(identity)` and the latest to end is returned; `fn` is not called and
        nothing is spent. Otherwise `fn()` measures: it returns the results (measures,
        questions, answered, ended and the rest) as a mapping laid over the identity, or the
        whole `Run`. The run is recorded and returned as the server reads it back.

        A partial run is not a hit. `fn` may not change an identity field: a result filed
        under a configuration it did not measure is the false hit this exists to prevent.
        """
        want = key(identity)
        if not force:
            # checked here too: a server that predates ?key= answers every run, and none is a hit
            held = [r for r in self.runs(key=want, completion="complete").data if key(r) == want]
            if held:
                return max(held, key=lambda r: (r.ended, r.when))
        got = fn()
        run = Run.load(dump(got) if isinstance(got, Run) else {**dump(identity), **dump(got)})
        if key(run) != want:
            raise Invalid(f"measure: {run.id} changed its measurement identity while it was measured")
        self.record(runs=[run])
        return _one(self.runs(id=run.id, key=want, project=self.project).data, "run", run.id)

    def studies(self, id: str | None = None, project: str | None = None, limit: int | None = None) -> list[Study]:
        _check_limit(limit)
        out = self.http.get("/v1/research/studies", {"id": id, "project": project, "limit": limit})
        return _cap([Study.load(x) for x in out.get("data") or []], limit)

    def papers(
        self,
        id: str | None = None,
        study: str | None = None,
        cites: str | None = None,
        project: str | None = None,
        limit: int | None = None,
    ) -> list[Paper]:
        _check_limit(limit)
        out = self.http.get(
            "/v1/research/papers", {"id": id, "study": study, "cites": cites, "project": project, "limit": limit}
        )
        return _cap([Paper.load(x) for x in out.get("data") or []], limit)

    def compare(self, a: str, b: str, project: str | None = None) -> Comparison:
        """Two canonical runs side by side: what blocks the comparison, the config they differ in, the deltas."""
        return Comparison.load(self.http.get("/v1/research/compare", {"a": a, "b": b, "project": project}))

    # ── experiment plane ─────────────────────────────────────────────────────────

    def ingest(
        self, experiments: list[Mapping[str, Any]] | None = None, attempts: list[Mapping[str, Any]] | None = None
    ) -> Ack:
        """File experiment and attempt versions in one batch, idempotent by content."""
        stamped_exps: list[dict[str, Any]] = []
        for exp in experiments or []:
            row = dict(exp)
            if not row.get("ts"):
                row["ts"] = int(time.time())
            stamped_exps.append(row)
        ack = Ack.load(
            self.http.post("/v1/research/experiments", {"experiments": stamped_exps, "attempts": attempts or []})
        )
        self._filed(ack.project, "experiments and attempts")
        return ack

    def query(
        self,
        project: str | None = None,
        kind: str | None = None,
        *,
        include_retracted: bool = False,
        limit: int | None = None,
    ) -> list[Record]:
        """Canonical experiments of a project (default the client's), narrowed to one kind."""
        _check_limit(limit)
        params: dict[str, Any] = {"project": project or self.project, "kind": kind, "limit": limit}
        if include_retracted:
            params["include_retracted"] = True
        out = self.http.get("/v1/research/experiments", params)
        rows = [Record.load(x) for x in out.get("data") or []]
        if not include_retracted:
            rows = [
                r
                for r in rows
                if r.revision.strip().lower() != "retracted"
                and r.status.strip().lower() != "retracted"
                and not (isinstance(r.meta, Mapping) and bool(r.meta.get("retracted")))
            ]
        return _cap(rows, limit)

    def experiment_versions(self, id: str, project: str | None = None) -> list[Record]:
        """Read all retained versions (including retracted/superseded) of an experiment id."""
        out = self.http.get("/v1/research/experiments/versions", {"id": id, "project": project or self.project})
        raw_versions = (out.get("versions") if isinstance(out, Mapping) else None) or []
        return [Record.load(x) for x in raw_versions]

    def query_experiments(
        self,
        *,
        study: str | None = None,
        verdict: str | None = None,
        repo: str | None = None,
        backend: str | None = None,
        search: str | None = None,
        include_failures: bool = True,
        include_retracted: bool = False,
        project: str | None = None,
        limit: int | None = None,
    ) -> list[Record]:
        """Rich query across canonical cloud experiments by study, verdict, repo, backend, and search."""
        import json as _json
        from .protocol import epistemic_verdict

        _check_limit(limit)
        raw_want = verdict.strip().lower() if verdict else None
        want_v = epistemic_verdict(verdict) if verdict else None
        want_b = backend.strip().lower() if backend else None
        tokens = [t.lower() for t in (search or "").split() if t.strip()]
        has_client_filters = any((study, verdict, repo, backend, tokens)) or not include_failures
        out: list[Record] = []
        for rec in self.query(
            project=project,
            include_retracted=include_retracted,
            limit=None if has_client_filters else limit,
        ):
            meta = rec.meta if isinstance(rec.meta, Mapping) else {}
            is_ret = (
                rec.revision.strip().lower() == "retracted"
                or rec.status.strip().lower() == "retracted"
                or bool(meta.get("retracted"))
            )
            if is_ret and want_v == "proven" and raw_want in ("proven", "win"):
                continue
            ev = epistemic_verdict(str(meta.get("verdict") or ""))
            screen_v = str(meta.get("screen_verdict") or "").strip().lower()
            if not include_failures and ev == "refuted":
                continue
            rec_study = str(meta.get("study") or rec.task or "")
            if study and rec_study != study and study.lower() not in rec_study.lower():
                continue
            if raw_want == "promising_inconclusive":
                if screen_v != "promising_inconclusive":
                    continue
            elif want_v and ev != want_v:
                continue
            rec_repo = str(meta.get("repo") or rec.subject.split("/")[0] if rec.subject else "")
            if repo and rec_repo != repo and repo not in rec.subject:
                continue
            rec_backend = str(meta.get("backend") or rec.subject)
            if want_b and want_b not in rec_backend.lower():
                continue
            if tokens:
                blob = f"{rec.id} {rec.subject} {rec.task} {_json.dumps(meta, sort_keys=True)}".lower()
                if not all(tok in blob for tok in tokens):
                    continue
            out.append(rec)
        return _cap(out, limit)

    def prior_failures(self, domain_or_study: str | None = None, *, project: str | None = None) -> list[Record]:
        """Return refuted cloud experiments carrying failure_diagnosis / because."""
        needle = domain_or_study.strip().lower() if domain_or_study else None
        out: list[Record] = []
        for rec in self.query_experiments(verdict="refuted", include_failures=True, project=project):
            if needle:
                meta = rec.meta if isinstance(rec.meta, Mapping) else {}
                hay = f"{rec.id} {rec.subject} {rec.task} {meta.get('study', '')} {meta.get('repo', '')}".lower()
                if needle not in hay:
                    continue
            out.append(rec)
        return out

    def recommended_experiments(
        self, domain: str | None = None, *, top_k: int = 10, project: str | None = None
    ) -> list[Any]:
        """Synthesize ranked open Opportunity items from cloud experiments and run notes."""
        import json as _json
        from .protocol import Opportunity

        ops: dict[str, Opportunity] = {}
        needle = domain.strip().lower() if domain else None
        for rec in self.query(project=project):
            meta = rec.meta if isinstance(rec.meta, Mapping) else {}
            nxt = str(meta.get("next_hypothesis") or "").strip()
            if not nxt:
                continue
            dom = str(meta.get("study") or rec.task or "general")
            if needle and needle not in dom.lower() and needle not in rec.id.lower():
                continue
            verdict = str(meta.get("verdict") or "").lower()
            gain = 0.20 if verdict in ("proven", "win") else 0.12
            op_id = f"{rec.id}->cloud-followup"
            ops[op_id] = Opportunity(
                opportunity_id=op_id,
                domain=dom,
                objective=f"{dom}:followup",
                current_best=rec.value,
                proposed_approach=nxt,
                expected_improvement=gain,
                compute_cost=1.0,
                related_experiments=[rec.id],
                trigger_rule=f"cloud_next_hypothesis:{rec.id}",
                status="open",
            )
        for run in self.runs(project=project).data:
            if not run.notes:
                continue
            try:
                notes = _json.loads(run.notes)
            except ValueError:
                continue
            if not isinstance(notes, Mapping):
                continue
            nxt = str(notes.get("next_hypothesis") or "").strip()
            if not nxt:
                continue
            dom = run.study or run.benchmark or "general"
            if needle and needle not in dom.lower() and needle not in run.id.lower():
                continue
            op_id = f"{run.id}->cloud-followup"
            ops.setdefault(
                op_id,
                Opportunity(
                    opportunity_id=op_id,
                    domain=dom,
                    objective=f"{dom}:followup",
                    current_best=run.measures[0].value if run.measures else 0.0,
                    proposed_approach=nxt,
                    expected_improvement=0.15,
                    compute_cost=1.0,
                    related_experiments=[run.id],
                    trigger_rule=f"cloud_run_notes:{run.id}",
                    status="open",
                ),
            )
        ranked = sorted(ops.values(), key=lambda o: (-o.priority_score, o.opportunity_id))
        return ranked[: max(0, top_k)]

    def totals(self, project: str | None = None) -> Totals:
        return Totals.load(self.http.get("/v1/research/totals", {"project": project}))

    def projects(self) -> list[Summary]:
        return [Summary.load(x) for x in self.http.get("/v1/research/projects").get("data") or []]

    def artifact(self, art: Artifact | Mapping[str, Any]) -> Stored:
        """File an artifact record whose `content` is base64; the server hashes the bytes."""
        return Stored.load(self.http.post("/v1/research/artifacts", dump(art)))

    def upload_artifact(
        self,
        kind: str,
        run_id: str,
        data: bytes,
        media_type: str = "application/octet-stream",
        canonicalization: str = "raw",
        compression: str = "none",
        artifact_id: str | None = None,
    ) -> Stored:
        """File bytes as a `snapshot` or `report` of a run, stamped with this checkout's git state."""
        sha = hashlib.sha256(data).hexdigest()
        g = self._state()
        return self.artifact(
            Artifact(
                sha256=sha,
                content=base64.b64encode(data).decode(),
                kind=kind,
                run_id=run_id,
                git_sha=g["git_sha"],
                git_branch=g["git_branch"],
                git_dirty=g["git_dirty"],
                lib_versions=provenance.lib_versions(self.libs),
                artifact_id=artifact_id or f"{run_id}:{kind}",
                content_sha256=sha,
                media_type=media_type,
                canonicalization=canonicalization,
                compression=compression,
                uncompressed_size=len(data),
            )
        )

    def upload_json_artifact(self, kind: str, run_id: str, value: Any) -> Stored:
        """File a value as RFC 8785 JSON; its SHA-256 is `canonical.digest(value)`."""
        return self.upload_artifact(kind, run_id, canonical.canonicalize(value), "application/json", "rfc8785")

    def artifacts(
        self,
        run: str | None = None,
        since: int | None = None,
        project: str | None = None,
        limit: int | None = None,
    ) -> list[Artifact]:
        """The diary feed, newest first, as metadata; bytes are read by `get_artifact`."""
        _check_limit(limit)
        out = self.http.get("/v1/research/artifacts", {"run": run, "since": since, "project": project, "limit": limit})
        return _cap([Artifact.load(x) for x in out.get("data") or []], limit)

    def get_artifact(self, sha256: str, project: str | None = None) -> bytes:
        """An artifact's bytes by content hash, within the caller's org and project."""
        from urllib.parse import quote

        return self.http.call(
            "GET", f"/v1/research/artifacts/{quote(sha256, safe='')}", {"project": project}, None, True
        )

    def evidence(
        self,
        ev: Evidence | Mapping[str, Any],
        *,
        idempotency_key: str | None = None,
    ) -> Evidence:
        """File one versioned evidence record at `POST /v1/research/evidence`."""
        hdrs = {"Idempotency-Key": idempotency_key} if idempotency_key else None
        return Evidence.load(self.http.post("/v1/research/evidence", dump(ev), extra_headers=hdrs))

    def evidence_versions(self, uri: str) -> list[Evidence]:
        """Read a uri's evidence versions newest-first (`GET /v1/research/evidence?uri=`)."""
        out = self.http.get("/v1/research/evidence", {"uri": uri})
        return [Evidence.load(x) for x in out.get("data") or []]

    def get_evidence(self, id: str) -> Evidence:
        """Read one evidence version with its content (`GET /v1/research/evidence/{id}`)."""
        from urllib.parse import quote

        return Evidence.load(self.http.get(f"/v1/research/evidence/{quote(id, safe='')}"))

    def list_machines(
        self,
        *,
        only_online: bool = True,
        capability: str | None = None,
        backend: str | None = None,
        exclude_busy: bool = False,
    ) -> list[Any]:
        """Discover linked machines (`hanzod` Desktop nodes, `hanzo link` hosts, `dgx`) from `/v1/compute/fleet/workers`."""
        from . import tasks as _tasks

        return _tasks.list_machines(
            self,
            only_online=only_online,
            capability=capability,
            backend=backend,
            exclude_busy=exclude_busy,
        )

    def dispatch_task(
        self,
        payload: Mapping[str, Any],
        *,
        target: str | None = None,
        activity_type: str = "research.bench",
        when_idle_only: bool = True,
        required_backend: str | None = None,
        min_memory_gb: float | None = None,
        max_compute_seconds: int | None = None,
        client_wait_timeout_seconds: float | None = None,
        sandbox: str | None = None,
        study_id: str | None = None,
        hypothesis_id: str | None = None,
        idempotency_key: str | None = None,
        force_new: bool = False,
        dry_run: bool = False,
        job_id: str | None = None,
        run_id: str | None = None,
        namespace: str = "gpu-jobs",
        retry_policy: Mapping[str, Any] | None = None,
        heartbeat_timeout: str = "60s",
        start_to_close_timeout: str | None = None,
        request_id: str | None = None,
        identity: str = "",
    ) -> dict[str, Any]:
        """Dispatch a busy-aware, idempotent standalone activity to `hanzoai/tasks` (`/v1/workflow/namespaces/<ns>/activities`)."""
        from . import tasks as _tasks

        return _tasks.dispatch_task(
            self,
            payload,
            target=target,
            activity_type=activity_type,
            when_idle_only=when_idle_only,
            required_backend=required_backend,
            min_memory_gb=min_memory_gb,
            max_compute_seconds=max_compute_seconds,
            client_wait_timeout_seconds=client_wait_timeout_seconds,
            sandbox=sandbox,
            study_id=study_id,
            hypothesis_id=hypothesis_id,
            idempotency_key=idempotency_key,
            force_new=force_new,
            dry_run=dry_run,
            job_id=job_id,
            run_id=run_id,
            namespace=namespace,
            retry_policy=retry_policy,
            heartbeat_timeout=heartbeat_timeout,
            start_to_close_timeout=start_to_close_timeout,
            request_id=request_id,
            identity=identity,
        )

    def dispatch_fleet_job(
        self,
        payload: Mapping[str, Any],
        *,
        target: str | None = None,
        activity_type: str = "research.bench",
        namespace: str = "gpu-jobs",
        idempotency_key: str | None = None,
        when_idle_only: bool = True,
        max_compute_seconds: int | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Dispatch a fleet job via `/v1/workflow/namespaces/gpu-jobs/activities`."""
        return self.dispatch_task(
            payload,
            target=target,
            activity_type=activity_type,
            namespace=namespace,
            idempotency_key=idempotency_key,
            when_idle_only=when_idle_only,
            max_compute_seconds=max_compute_seconds,
            **kwargs,
        )

    def list_activities(
        self,
        *,
        namespace: str = "gpu-jobs",
        active_only: bool = False,
        target: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """List activities in `/v1/workflow/namespaces/<ns>/activities`."""
        from . import tasks as _tasks

        return _tasks.list_activities(
            self,
            namespace=namespace,
            active_only=active_only,
            target=target,
            limit=limit,
        )

    def describe_activity(
        self,
        job_id: str,
        *,
        run_id: str | None = None,
        namespace: str = "gpu-jobs",
    ) -> dict[str, Any]:
        """Read one activity's live status and result by ID."""
        from . import tasks as _tasks

        return _tasks.describe_activity(self, job_id, run_id=run_id, namespace=namespace)

    def cancel_activity(
        self,
        job_id: str,
        *,
        run_id: str | None = None,
        reason: str = "",
        namespace: str = "gpu-jobs",
    ) -> dict[str, Any]:
        """Cancel a queued or running activity by ID (run id resolved when omitted)."""
        from . import tasks as _tasks

        return _tasks.cancel_activity(self, job_id, run_id=run_id, reason=reason, namespace=namespace)

    def find_duplicate_activities(
        self,
        *,
        namespace: str = "gpu-jobs",
        target: str | None = None,
        cancel: bool = False,
        reason: str = "duplicate of an older identical active job",
    ) -> dict[str, Any]:
        """Group identical active activities; with `cancel=True`, cancel all but the oldest of each group."""
        from . import tasks as _tasks

        return _tasks.find_duplicate_activities(
            self, namespace=namespace, target=target, cancel=cancel, reason=reason
        )

    def submit_gpu_job(
        self,
        payload: Mapping[str, Any],
        *,
        job_type: str = "research.bench",
        gpu: str | None = None,
        target: str | None = None,
        activity_type: str | None = None,
        when_idle_only: bool = True,
        required_backend: str | None = None,
        min_memory_gb: float | None = None,
        job_id: str | None = None,
        run_id: str | None = None,
        namespace: str = "gpu-jobs",
        retry_policy: Mapping[str, Any] | None = None,
        heartbeat_timeout: str = "60s",
        start_to_close_timeout: str = "1800s",
        request_id: str | None = None,
        identity: str = "",
    ) -> dict[str, Any]:
        """Submit a remote GPU/compute activity to `/v1/workflow/namespaces/<ns>/activities`."""
        return self.dispatch_task(
            payload,
            target=target if target is not None else gpu,
            activity_type=activity_type or job_type,
            when_idle_only=when_idle_only,
            required_backend=required_backend,
            min_memory_gb=min_memory_gb,
            job_id=job_id,
            run_id=run_id,
            namespace=namespace,
            retry_policy=retry_policy,
            heartbeat_timeout=heartbeat_timeout,
            start_to_close_timeout=start_to_close_timeout,
            request_id=request_id,
            identity=identity,
        )

    def wait_gpu_job(
        self,
        job_id: str,
        *,
        run_id: str | None = None,
        namespace: str = "gpu-jobs",
        timeout_sec: float = 600.0,
        poll_interval_sec: float = 2.0,
        sse_read_timeout_sec: float = 15.0,
    ) -> dict[str, Any]:
        """Poll a submitted GPU workflow activity across busy deferrals until a terminal state is reached."""
        from . import tasks as _tasks

        return _tasks.wait_gpu_job(
            self,
            job_id,
            run_id=run_id,
            namespace=namespace,
            timeout_sec=timeout_sec,
            poll_interval_sec=poll_interval_sec,
            sse_read_timeout_sec=sse_read_timeout_sec,
        )

    def release_gpu_job(
        self,
        activity_id: str,
        run_id: str | None = None,
        *,
        reason: str = "busy",
        identity: str = "",
        delay_seconds: int = 10,
        namespace: str = "gpu-jobs",
    ) -> dict[str, Any]:
        """Release/defer a claimed activity when the worker is busy without failing the job."""
        from . import tasks as _tasks

        return _tasks.release_gpu_job(
            self,
            activity_id,
            run_id,
            reason=reason,
            identity=identity,
            delay_seconds=delay_seconds,
            namespace=namespace,
        )

    def orchestrate_across_machines(
        self,
        tasks_or_command: Any,
        *,
        target: str | Sequence[str] | None = None,
        pool: str | Sequence[str] | None = None,
        capability: str | None = "research.bench",
        backend: str | None = None,
        activity_type: str = "research.bench",
        fanout: bool = False,
        wait: bool = False,
        when_idle_only: bool = True,
        min_memory_gb: float | None = None,
        max_compute_seconds: int | None = None,
        sandbox: str | None = None,
        study_id: str | None = None,
        hypothesis_id: str | None = None,
        idempotency_key: str | None = None,
        force_new: bool = False,
        dry_run: bool = False,
        namespace: str = "gpu-jobs",
        timeout_sec: float = 600.0,
        poll_interval_sec: float = 2.0,
    ) -> list[dict[str, Any]]:
        """Orchestrate research tasks across linked `hanzod` / `hanzo link` machines (`--target evo,dgx`, `fanout`, or best-idle)."""
        from . import tasks as _tasks

        return _tasks.orchestrate_across_machines(
            self,
            tasks_or_command,
            target=target,
            pool=pool,
            capability=capability,
            backend=backend,
            activity_type=activity_type,
            fanout=fanout,
            wait=wait,
            when_idle_only=when_idle_only,
            min_memory_gb=min_memory_gb,
            max_compute_seconds=max_compute_seconds,
            sandbox=sandbox,
            study_id=study_id,
            hypothesis_id=hypothesis_id,
            idempotency_key=idempotency_key,
            force_new=force_new,
            dry_run=dry_run,
            namespace=namespace,
            timeout_sec=timeout_sec,
            poll_interval_sec=poll_interval_sec,
        )

    orchestrate_tasks = orchestrate_across_machines

    def create_schedule(
        self,
        schedule_id: str,
        *,
        interval: str | None = None,
        cron: str | None = None,
        target: str | None = None,
        activity_type: str = "research.tick",
        workflow_type: str | None = None,
        input_payload: Mapping[str, Any] | None = None,
        command: str | None = None,
        campaign: str | None = None,
        executor: str | None = None,
        max_compute_seconds: int | None = None,
        when_idle_only: bool = True,
        required_backend: str | None = None,
        paused: bool = False,
        note: str = "",
        namespace: str = "gpu-jobs",
        retry_policy: Mapping[str, Any] | None = None,
        heartbeat_timeout: str = "60s",
        start_to_close_timeout: str = "1800s",
    ) -> dict[str, Any]:
        """Create a native `hanzoai/tasks` recurring or cron schedule in `/v1/workflow/namespaces/<ns>/schedules`."""
        from . import tasks as _tasks

        return _tasks.create_schedule(
            self,
            schedule_id,
            interval=interval,
            cron=cron,
            target=target,
            activity_type=activity_type,
            workflow_type=workflow_type,
            input_payload=input_payload,
            command=command,
            campaign=campaign,
            executor=executor,
            max_compute_seconds=max_compute_seconds,
            when_idle_only=when_idle_only,
            required_backend=required_backend,
            paused=paused,
            note=note,
            namespace=namespace,
            retry_policy=retry_policy,
            heartbeat_timeout=heartbeat_timeout,
            start_to_close_timeout=start_to_close_timeout,
        )

    def list_schedules(self, *, namespace: str = "gpu-jobs") -> list[dict[str, Any]]:
        """List native `hanzoai/tasks` schedules in `/v1/workflow/namespaces/<ns>/schedules`."""
        from . import tasks as _tasks

        return _tasks.list_schedules(self, namespace=namespace)

    def describe_schedule(self, schedule_id: str, *, namespace: str = "gpu-jobs") -> dict[str, Any]:
        """Describe one native `hanzoai/tasks` schedule."""
        from . import tasks as _tasks

        return _tasks.describe_schedule(self, schedule_id, namespace=namespace)

    def trigger_schedule(
        self,
        schedule_id: str,
        *,
        request_id: str = "",
        overlap_policy: str = "",
        namespace: str = "gpu-jobs",
    ) -> dict[str, Any]:
        """Trigger immediate execution of a native `hanzoai/tasks` schedule."""
        from . import tasks as _tasks

        return _tasks.trigger_schedule(
            self,
            schedule_id,
            request_id=request_id,
            overlap_policy=overlap_policy,
            namespace=namespace,
        )

    def pause_schedule(
        self,
        schedule_id: str,
        *,
        note: str = "",
        namespace: str = "gpu-jobs",
    ) -> dict[str, Any]:
        """Pause a native `hanzoai/tasks` schedule."""
        from . import tasks as _tasks

        return _tasks.pause_schedule(self, schedule_id, note=note, namespace=namespace)

    def resume_schedule(
        self,
        schedule_id: str,
        *,
        namespace: str = "gpu-jobs",
    ) -> dict[str, Any]:
        """Resume/unpause a native `hanzoai/tasks` schedule."""
        from . import tasks as _tasks

        return _tasks.resume_schedule(self, schedule_id, namespace=namespace)

    def delete_schedule(
        self,
        schedule_id: str,
        *,
        namespace: str = "gpu-jobs",
    ) -> dict[str, Any]:
        """Delete a native `hanzoai/tasks` schedule."""
        from . import tasks as _tasks

        return _tasks.delete_schedule(self, schedule_id, namespace=namespace)

    def experiment(
        self,
        kind: str,
        subject: str,
        task: str,
        metric: str = "accuracy",
        n_total: int = 0,
        note: str = "",
        hypothesis: str = "",
        predict: str = "",
        tags: list[str] | None = None,
        ts: int = 0,
    ) -> Experiment:
        """Get or create the experiment `kind:subject:task` and post it in flight (see `Experiment`)."""
        return Experiment(
            self,
            kind,
            subject,
            task,
            metric=metric,
            n_total=n_total,
            note=note,
            hypothesis=hypothesis,
            predict=predict,
            tags=tags,
            ts=ts,
        )

    def _state(self) -> dict[str, Any]:
        if self._git is None:
            self._git = provenance.git_state(self.repo)
        return self._git

    def _last_run_sha(self, exp_id: str) -> str:
        try:
            return next((e.git_sha for e in self.query() if e.id == exp_id), "")
        except Exception:
            return ""


def _check_limit(limit: int | None) -> None:
    if limit is not None and limit < 0:
        raise ValueError("limit must be non-negative")


def _cap(rows: list[Any], limit: int | None) -> list[Any]:
    return rows if limit is None else rows[:limit]


def _one(rows: list[Any], what: str, id: str) -> Any:
    if not rows:
        raise Missing(f"no canonical {what} {id!r}", 404)
    return rows[0]


class Experiment:
    """One experiment `kind:subject:task` on the experiment plane, structured as a falsifiable test.

    Posts itself in flight on creation; `record` files attempts, `snapshot`/`report` file
    artifacts, `log` keeps a running trail, `conclude`/`finish` seal it. The git state, the
    commit subjects since its last recorded run, the installed versions and the host are
    stamped without being asked for. A context manager seals it complete, or faulted on an
    exception.
    """

    def __init__(
        self,
        client: Research,
        kind: str,
        subject: str,
        task: str,
        metric: str = "accuracy",
        n_total: int = 0,
        note: str = "",
        hypothesis: str = "",
        predict: str = "",
        tags: list[str] | None = None,
        ts: int = 0,
    ):
        self.c = client
        self.kind, self.subject, self.task, self.metric = kind, subject, task, metric
        self.id = f"{kind}:{subject}:{task}"
        self.n_total = n_total
        self._ok = 0
        self._n = 0
        self.hypothesis = hypothesis
        self.predict = predict
        self.verdict = ""
        self.because = ""
        self._log: list[str] = []
        self.tags: list[str] = list(tags or [])
        self.ts = ts
        self.prov = client._state()
        self.doc = provenance.caller_doc()
        self.note = note
        self.commits = provenance.commit_narrative(client.repo, since_sha=client._last_run_sha(self.id))
        self.libs = provenance.lib_versions(client.libs)
        self.host = provenance.host()
        self._post(status="running", value=0.0)

    def tag(self, *tags: str) -> Experiment:
        """Attach searchable tags to subsequent experiment posts."""
        for t in tags:
            if t and t not in self.tags:
                self.tags.append(t)
        return self

    def log(self, text: str) -> Experiment:
        """Append to the running log that travels with the run."""
        self._log.append(text)
        return self

    def conclude(self, verdict: str, because: str = "", value: float | None = None) -> Ack:
        """Seal with a verdict (proven, refuted or inconclusive) and the reasoning that earns it."""
        if verdict not in VERDICTS:
            raise ValueError(f"verdict must be proven|refuted|inconclusive, got {verdict!r}")
        self.verdict = verdict
        self.because = because
        return self.finish(value=value)

    def record(self, item: str, model: str, result: Mapping[str, Any]) -> Ack:
        """File one attempt: `result` holds answer, correct, and optionally response, gold, source, status.
        A `faulted` or `failed` attempt is kept and left out of the score."""
        a = {
            "benchmark": self.task,
            "item": item,
            "model": model,
            "answer": result.get("answer", ""),
            "correct": bool(result.get("correct")),
            "response": result.get("response", ""),
            "gold": result.get("gold", ""),
            "source": result.get("source", "hanzo-measured"),
            "status": result.get("status", "complete"),
        }
        if a["status"] not in ("faulted", "failed"):
            self._n += 1
            self._ok += int(a["correct"])
        return self.c.ingest(attempts=[a])

    def snapshot(self, data: bytes | str, run_id: str | None = None) -> Stored:
        """File PNG bytes (or a path to them) as a snapshot of this run."""
        raw = data if isinstance(data, (bytes, bytearray)) else open(data, "rb").read()
        return self.c.upload_artifact(
            "snapshot", run_id or self.id, bytes(raw), "image/png", artifact_id=f"{self.id}:snapshot"
        )

    def report(self, data: bytes | str, run_id: str | None = None) -> Stored:
        """File HTML or Markdown as a report of this run."""
        raw = data if isinstance(data, (bytes, bytearray)) else str(data).encode()
        return self.c.upload_artifact(
            "report", run_id or self.id, bytes(raw), "text/plain", artifact_id=f"{self.id}:report"
        )

    def finish(self, value: float | None = None) -> Ack:
        """Seal complete with the final number (from the recorded attempts when not given). A stated
        hypothesis with no verdict seals inconclusive: a finished run never reads as a proof by default."""
        if value is None:
            value = round(100.0 * self._ok / self._n, 2) if self._n else 0.0
        if self.hypothesis and not self.verdict:
            self.verdict = "inconclusive"
        return self._post(status="complete", value=value)

    def _post(self, status: str, value: float) -> Ack:
        e = {
            "id": self.id,
            "kind": self.kind,
            "subject": self.subject,
            "task": self.task,
            "metric": self.metric,
            "value": value,
            "n": self._n,
            "n_total": self.n_total,
            "status": status,
            "git_sha": self.prov["git_sha"],
            "git_branch": self.prov["git_branch"],
            "git_dirty": self.prov["git_dirty"],
            "lib_versions": self.libs,
            "ts": self.ts if self.ts else int(time.time()),
            "meta": {
                "doc": self.doc,
                "commits": self.commits,
                "note": self.note,
                "host": self.host,
                "hypothesis": self.hypothesis,
                "predict": self.predict,
                "verdict": self.verdict,
                "because": self.because,
                "log": self._log,
            },
        }
        if self.tags:
            e["tags"] = list(self.tags)
        return self.c.ingest(experiments=[e])

    def __enter__(self) -> Experiment:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc_type is not None:
            self._post(status="faulted", value=0.0)
        else:
            self.finish()
