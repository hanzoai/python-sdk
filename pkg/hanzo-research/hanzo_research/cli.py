"""`hanzo-research`: file, grant, read, compare, and autonomously run research from a shell.

    hanzo-research post runs.jsonl --grant public --publishable
    hanzo-research runs --benchmark decision.latency --limit 10
    hanzo-research studies --json
    hanzo-research status RUN_STUDY_OR_JOB_ID
    hanzo-research jobs --active --limit 5
    hanzo-research ledger --limit 10
    hanzo-research query --dir ~/.hanzo/research --study bitcos --verdict proven
    hanzo-research failures --dir ~/.hanzo/research --domain bitcos
    hanzo-research next --dir ~/.hanzo/research --top-k 5
    hanzo-research impact --lineage bench_lineage.json --changed-paths changed.txt
    hanzo-research tick --dir ~/.hanzo/research --campaign campaigns/ml_kernels_and_quant.json --executor scripts/ml_research_executor.py
    hanzo-research loop --dir ~/.hanzo/research --campaign campaigns/ml_kernels_and_quant.json --executor scripts/ml_research_executor.py --max-ticks 10 --budget-minutes 60 --idle-exit
    hanzo-research sync --dir ~/.hanzo/research

Every answer is JSON on stdout. The token is HANZO_API_KEY, else `hanzo auth token`.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from typing import Any, Iterable
from urllib.parse import quote

from .benchmark import Arena
from .client import Research
from .controller import AutonomousController, CampaignRegistry
from .errors import Error, Missing
from .protocol import LocalResearchLedger
from .provenance import capture
from .testing import impacted_benchmarks
from .wire import dump

KINDS = {"run": "runs", "benchmark": "benchmarks", "study": "studies", "paper": "papers"}
DEFAULT_LEDGER = os.path.expanduser("~/.hanzo/research")
_CMD_ALIASES = {
    "study": "studies",
    "run": "runs",
    "machine": "machines",
    "job": "jobs",
}


def _default_ledger_dir() -> str:
    return os.environ.get("HANZO_RESEARCH_DIR") or os.path.expanduser("~/.hanzo/research")


def read(path: str) -> Any:
    """A JSON document, or the records of a JSON Lines file, from a path or `-` for stdin."""
    text = sys.stdin.read() if path == "-" else open(path, encoding="utf-8").read()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return [json.loads(line) for line in text.splitlines() if line.strip()]


def _read_lines_arg(raw: str | None) -> list[str] | None:
    if raw is None:
        return None
    p = Path(raw)
    if p.is_file():
        return [ln.strip() for ln in p.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return [x.strip() for x in raw.split(",") if x.strip()]


def plan(doc: Any, kind: str) -> dict[str, list[Any]]:
    """What a document files, by kind: a plan's keys, else its records as one kind."""
    if isinstance(doc, dict) and any(k in doc for k in KINDS.values()):
        return {k: list(doc[k]) for k in ("benchmarks", "studies", "runs", "papers") if doc.get(k)}
    return {KINDS[kind]: doc if isinstance(doc, list) else [doc]}


def _add_auto_args(s: argparse.ArgumentParser, *, require_executor: bool = False) -> None:
    s.add_argument("--dir", default=DEFAULT_LEDGER, help="local shared research ledger directory")
    s.add_argument("--state", help="controller state directory (default: <dir>/controller)")
    s.add_argument("--campaign", "--registry", dest="campaign", help="campaign registry JSON")
    s.add_argument("--executor", required=require_executor, help="progressive A/B stage executor binary or script")
    s.add_argument("--repo-dir", default=".", help="repository checkout directory")
    s.add_argument("--changed-paths", help="newline file or comma list of changed repo paths")
    s.add_argument("--changed-artifacts", help="newline file or comma list of changed artifact hashes")
    s.add_argument("--lineage", help="bench_lineage.json dependency manifest")
    s.add_argument("--max-trials", type=int, default=64, help="maximum trials per objective")
    s.add_argument("--timeout-minutes", type=int, default=30, help="per-stage timeout in minutes")
    s.add_argument("--auto-sync", action=argparse.BooleanOptionalAction, default=True)
    s.add_argument(
        "--via-tasks",
        action="store_true",
        help="execute progressive A/B benchmark stages remotely through hanzoai/tasks",
    )
    s.add_argument(
        "--remote-target",
        help="target linked machine id (e.g. 'dgx') or 'any' when running stages via hanzoai/tasks",
    )


def _validate_limit(limit: int | None) -> int | None:
    if limit is not None and limit < 0:
        raise ValueError("--limit must be non-negative")
    return limit


def _cap(out: Any, limit: int | None) -> Any:
    limit = _validate_limit(limit)
    if limit is None:
        return out
    if isinstance(out, list):
        return out[:limit]
    if hasattr(out, "data") and isinstance(out.data, list):
        out.data = out.data[:limit]
    return out


def _positive_limit(raw: str) -> int:
    value = int(raw)
    if value <= 0:
        raise argparse.ArgumentTypeError("limit must be positive")
    return value


def _check_reply(value: Any) -> None:
    if isinstance(value, dict) and (
        value.get("error") is not None or value.get("ok") is False or value.get("status") == "error"
    ):
        raise Error("research lookup returned an error")


def _exact_record(result: Any, record_id: str, project: str | None) -> Any:
    # The typed wire decoder defaults absent lists to []. Validate the original
    # response first so API failures never become evidence that a record is absent.
    _check_reply(result)
    envelope = result if isinstance(result, dict) else {}
    rows = envelope.get("data", result)
    if rows is None and envelope.get("total") == 0:
        rows = []
    if isinstance(rows, dict) and "id" in rows:
        rows = [rows]
    if not isinstance(rows, list):
        raise Error("invalid research status response")
    if envelope.get("total", len(rows)) != len(rows) or envelope.get("next") or envelope.get("truncated"):
        raise Error("incomplete research status response")
    if not rows:
        return None
    if len(rows) != 1 or not isinstance(rows[0], dict) or rows[0].get("id") != record_id:
        raise Error("ambiguous or mismatched research record")
    if project and rows[0].get("project") != project:
        raise Error("unexpected project in research record")
    return rows[0]


def _status(client: Research, args: argparse.Namespace) -> Any:
    """Only explicit misses permit a fallback, using the same authenticated transport."""
    from .tasks import annotate_waiting

    record_id = args.id.strip()
    if record_id in ("", ".", ".."):
        raise ValueError("status requires a valid id")
    project = args.scope or args.project or os.environ.get("RESEARCH_PROJECT")
    query = {"id": record_id, "project": project}
    for kind, label in (("runs", "run"), ("studies", "study")):
        try:
            result = client.http.get(f"/v1/research/{kind}", query)
        except Missing:
            continue
        record = _exact_record(result, record_id, project)
        if record is not None:
            return {**record, "kind": label}

    # A point lookup must not re-resolve a denied request through the default login.
    parts = (args.namespace, record_id, args.run_id or record_id)
    if any(not part.strip() or part in (".", "..") for part in parts):
        raise ValueError("invalid job path")
    ns, job_id, execution = (quote(part, safe="") for part in parts)
    path = f"/v1/workflow/namespaces/{ns}/activities"
    try:
        job = client.http.get(f"{path}/{job_id}/{execution}")
    except Missing:
        # Scheduled activities can have an execution ID different from the job ID.
        # Resolve it once from the queue, never by polling or switching accounts.
        if args.run_id:
            raise
        rows = client.list_activities(namespace=args.namespace, limit=5000)
        if len(rows) >= 5000:
            raise Error("incomplete job listing, specify --run-id") from None
        matches = [row for row in rows if record_id in (row.get("id"), row.get("runId"))]
        if not matches:
            raise Error(f"no run, study, or job {record_id!r} resolved, check the namespace and --run-id") from None
        if len(matches) != 1:
            raise Error("unable to resolve a unique job execution, specify --run-id") from None
        wf, run = matches[0].get("id"), matches[0].get("runId")
        if not all(isinstance(v, str) and v.strip() and v not in (".", "..") for v in (wf, run)):
            raise Error("invalid job execution") from None
        if wf == run == record_id:
            raise
        job = client.http.get(f"{path}/{quote(wf, safe='')}/{quote(run, safe='')}")
    _check_reply(job)
    if not isinstance(job, dict) or not (job.get("status") or job.get("state")):
        raise Error("invalid job lookup response")
    ref = job["execution"] if isinstance(job.get("execution"), dict) else {}
    if record_id not in (job.get("id"), job.get("activityId"), ref.get("workflowId"), ref.get("runId")):
        raise Error("mismatched job lookup")
    if args.run_id and args.run_id not in (ref.get("runId"), job.get("runId")):
        raise Error("mismatched job execution")
    payload = job["input"] if isinstance(job.get("input"), dict) else {}
    if project and project not in (job.get("project"), payload.get("project")):
        raise Error("unexpected project in job lookup")
    if ref.get("workflowId"):
        job.setdefault("id", ref["workflowId"])
    if ref.get("runId"):
        job.setdefault("runId", ref["runId"])
    return {**annotate_waiting(client, job), "kind": "job"}


CORRELATION_FILTERS = (
    "experiment_group", "benchmark", "study", "metric", "category", "agent_model",
    "agent_harness", "mcp_client", "completion", "baseline_model", "baseline_harness", "source",
)


def main(argv: Iterable[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="hanzo-research", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("--base", help="API base (RESEARCH_BASE, else https://api.hanzo.ai)")
    p.add_argument("--org", help="act in this org (X-Org-Id); the token must belong to it")
    p.add_argument("--project", help="the token's project (default: its claim)")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("post", help="file records from a JSON or JSON Lines file")
    s.add_argument("file")
    s.add_argument("--kind", choices=KINDS, default="run", help="what a bare record or list is (default run)")
    s.add_argument("--grant", choices=("private", "org", "public"), help="then set the filed runs' visibility")
    s.add_argument("--publishable", action=argparse.BooleanOptionalAction, help="with the grant: commons consent")
    s.add_argument("--trainable", action=argparse.BooleanOptionalAction, help="with the grant: training consent")
    s.add_argument("--dry", action="store_true", help="print the bodies, file nothing")

    s = sub.add_parser("list", help="canonical records")
    s.add_argument(
        "what",
        nargs="?",
        default="runs",
        choices=("runs", "benchmarks", "studies", "papers", "experiments", "artifacts", "projects", "totals"),
    )
    for f in ("id", "benchmark", "system", "study", "completion", "since", "until", "kind", "run", "cites"):
        s.add_argument(f"--{f}")
    s.add_argument("--public", metavar="ORG", help="runs: that org's public runs, read with no credential")
    s.add_argument("--in", dest="scope", help="narrow to one project of the org")
    s.add_argument("--limit", type=int, help="maximum records to return")

    s = sub.add_parser("studies", aliases=["study"], help="canonical studies (shorthand for `list studies`)")
    s.add_argument("--id")
    s.add_argument("--project", "--scope", "--in", dest="scope", help="narrow to one project of the org")
    s.add_argument("--limit", type=int, help="maximum records to return")

    s = sub.add_parser("runs", aliases=["run"], help="canonical runs (shorthand for `list runs`)")
    for f in ("id", "benchmark", "system", "study", "completion", "since", "until"):
        s.add_argument(f"--{f}")
    s.add_argument("--public", metavar="ORG", help="that org's public runs, read with no credential")
    s.add_argument("--project", "--scope", "--in", dest="scope", help="narrow to one project of the org")
    s.add_argument("--limit", type=int, help="maximum records to return")

    s = sub.add_parser("status", help="resolve a run, study, or job by id")
    s.add_argument("id")
    s.add_argument("--namespace", default="gpu-jobs", help="hanzoai/tasks namespace for job lookup (default gpu-jobs)")
    s.add_argument("--run-id", help="optional task run id for job lookup")
    s.add_argument("--project", "--scope", "--in", dest="scope", help="narrow run/study lookup to one project of the org")

    s = sub.add_parser("get", help="one record's canonical version")
    s.add_argument("id")
    s.add_argument("--kind", choices=KINDS, default="run")
    s.add_argument("--public", metavar="ORG", help="a run of that org's public runs, read with no credential")

    s = sub.add_parser("grant", help="visibility and consent for runs, or an artifact by --sha256")
    s.add_argument("ids", nargs="*")
    s.add_argument("--sha256")
    s.add_argument("--visibility", choices=("private", "org", "public"))
    s.add_argument("--publishable", action=argparse.BooleanOptionalAction)
    s.add_argument("--trainable", action=argparse.BooleanOptionalAction)

    s = sub.add_parser("retract", help="withdraw a run: a version marked retracted")
    s.add_argument("id")
    s.add_argument("--why", required=True)

    s = sub.add_parser("compare", help="two runs side by side")
    s.add_argument("a")
    s.add_argument("b")

    s = sub.add_parser("correlate", help="compare agents across runs in the selected organization")
    for key in CORRELATION_FILTERS:
        s.add_argument("--" + key.replace("_", "-"))

    s = sub.add_parser("cancel", help="cancel a managed science dispatch by ID (use jobs cancel for a workflow activity)")
    s.add_argument("id", help="managed dispatch ID")

    s = sub.add_parser("provenance", help="print what capture() reads here")
    s.add_argument("--repo")
    s.add_argument("--model", default="")
    s.add_argument("--weights")
    s.add_argument("--device", default="")
    s.add_argument("--dtype", default="")
    s.add_argument("--package", action="append", help="a distribution whose version pins the result")
    s.add_argument("--no-gpu", action="store_true")

    s = sub.add_parser("arena", help="the /v1/benchmark arena")
    s.add_argument("what", choices=("catalog", "leaderboard", "claims", "history", "compare", "presets"))
    s.add_argument("models", nargs="*", help="compare: two model ids")
    for f in ("benchmark", "model", "provider", "source", "protocol"):
        s.add_argument(f"--{f}")
    s.add_argument("--of", dest="owner", help="claims: only this org's")

    s = sub.add_parser("ledger", help="query the local shared WAL-backed research ledger")
    s.add_argument(
        "--dir",
        default=_default_ledger_dir(),
        help="shared ledger directory (default: $HANZO_RESEARCH_DIR or ~/.hanzo/research)",
    )
    s.add_argument("--repo")
    s.add_argument("--study")
    s.add_argument("--historical", action="store_true", default=None)
    s.add_argument("--limit", type=int, help="maximum records to return")

    s = sub.add_parser("query", help="rich query of experiments across local ledger (--dir) or /v1/research")
    s.add_argument("--dir", help="local ledger directory (omit to query cloud /v1/research)")
    s.add_argument("--study")
    s.add_argument("--verdict")
    s.add_argument("--repo")
    s.add_argument("--backend")
    s.add_argument("--search", help="free-text search tokens (e.g. 'gb10 32k decode')")
    s.add_argument("--include-failures", action=argparse.BooleanOptionalAction, default=True)
    s.add_argument("--limit", type=int, help="maximum records to return")

    s = sub.add_parser("failures", help="list refuted experiments with failure_diagnosis before proposing new runs")
    s.add_argument("--dir", help="local ledger directory (omit to query cloud /v1/research)")
    s.add_argument("--domain", help="study, repo, or domain substring filter")

    s = sub.add_parser("next", help="rank highest-ROI open research opportunities")
    s.add_argument("--dir", help="local ledger directory (omit to query cloud /v1/research)")
    s.add_argument("--domain", help="optional domain filter")
    s.add_argument("--top-k", type=int, default=10)

    s = sub.add_parser("impact", help="compute dependency-scoped regression benchmarks for changed paths")
    s.add_argument("--lineage", help="path to bench_lineage.json")
    s.add_argument("--tasks", help="comma-separated benchmark IDs (defaults to keys of --lineage)")
    s.add_argument("--changed-paths", help="newline file or comma-separated changed repo paths")
    s.add_argument("--changed-artifacts", help="newline file or comma-separated changed artifact hashes")

    s = sub.add_parser("sync-wal", help="upload local ledger experiments/artifacts to /v1/research with SHA-256 readback")
    s.add_argument("--dir", required=True, help="shared ledger directory")

    s = sub.add_parser("sync", help="sync local ledger to /v1/research across record and experiment planes")
    s.add_argument("--dir", default=DEFAULT_LEDGER, help="shared ledger directory")

    s = sub.add_parser("spool", help="drain local ResearchWal to /v1/research/evidence with fsynced cursor")
    s.add_argument("--wal", required=True, help="path to wal.jsonl")
    s.add_argument("--cursor", required=True, help="path to spool cursor json")

    s = sub.add_parser("opportunities", help="inspect prioritized research opportunities")
    s.add_argument("--dir", required=True, help="shared ledger directory")
    s.add_argument("--domain")

    s = sub.add_parser("tick", help="run one autonomous research cycle (pull -> select -> progressive A/B -> sync)")
    _add_auto_args(s, require_executor=True)

    s = sub.add_parser("loop", help="run continuous autonomous research cycles until budget or queue exhaustion")
    _add_auto_args(s, require_executor=True)
    s.add_argument("--max-ticks", type=int, default=10, help="maximum ticks (0 for unlimited)")
    s.add_argument("--budget-minutes", type=float, default=60.0, help="wall-clock budget in minutes")
    s.add_argument("--idle-exit", action=argparse.BooleanOptionalAction, default=True)
    s.add_argument("--sleep-seconds", type=float, default=0.0)

    s = sub.add_parser("controller", help="inspect, validate, or drive the autonomous controller")
    s.add_argument("action", choices=("status", "validate", "tick", "loop"))
    _add_auto_args(s, require_executor=False)
    s.add_argument("--max-ticks", type=int, default=10)
    s.add_argument("--budget-minutes", type=float, default=60.0)
    s.add_argument("--idle-exit", action=argparse.BooleanOptionalAction, default=True)
    s.add_argument("--sleep-seconds", type=float, default=0.0)

    s = sub.add_parser(
        "machines",
        aliases=["machine"],
        help="discover linked hanzod / hanzo link machines from /v1/compute/fleet/workers",
    )
    s.add_argument("--capability", help="filter by worker capability (e.g. research.bench, hanzod.run)")
    s.add_argument("--backend", help="filter by execution backend (CUDA, METAL, ROCM, VULKAN, CPU)")
    s.add_argument("--include-offline", action="store_true", help="include offline machines")
    s.add_argument("--exclude-busy", action="store_true", help="exclude currently busy machines")

    s = sub.add_parser("dispatch", help="dispatch or fan-out busy-aware, idempotent tasks across linked machines via hanzoai/tasks")
    s.add_argument("--command", required=True, help="shell command or JSON task payload to execute")
    s.add_argument("--type", dest="activity_type", default="research.bench", help="activity type (default research.bench)")
    s.add_argument("--target", help="target machine id (e.g. dgx) or 'any' (default: orchestrate best idle / fanout)")
    s.add_argument("--capability", default="research.bench", help="capability filter for orchestration")
    s.add_argument("--backend", help="required backend (CUDA, METAL, ROCM, VULKAN, CPU)")
    s.add_argument("--min-memory-gb", type=float, help="minimum memory in GiB")
    s.add_argument(
        "--max-compute-seconds",
        type=int,
        help="worker compute budget in seconds enforced inside the job (HIP-1403 §2.2; distinct from --timeout-sec client wait)",
    )
    s.add_argument("--sandbox", help="execution sandbox mode (e.g. workspace, vm, auto) without hand-escaping JSON")
    s.add_argument("--study", dest="study_id", help="HIP-1403 study id to attach to the queued job")
    s.add_argument("--hypothesis", dest="hypothesis_id", help="HIP-1403 pre-registered hypothesis id to attach to the queued job")
    s.add_argument(
        "--idempotency-key",
        "--key",
        dest="idempotency_key",
        help="explicit idempotency key: attaches if in-flight and reuses result if already completed (never runs twice)",
    )
    s.add_argument("--job-id", help="optional explicit activity/job id")
    s.add_argument(
        "--force-new",
        action="store_true",
        help="bypass automatic duplicate detection and intentionally spawn a fresh parallel job",
    )
    s.add_argument(
        "--dry-run",
        action="store_true",
        help="check target resolution and active/completed duplicates without dispatching",
    )
    s.add_argument("--namespace", default="gpu-jobs", help="hanzoai/tasks namespace (default gpu-jobs)")
    s.add_argument("--fanout", action="store_true", help="fan out across all matching linked machines")
    s.add_argument("--allow-when-busy", action="store_true", help="run even when machine reports busy")
    s.add_argument("--wait", action="store_true", help="wait for dispatched tasks to reach a terminal state")
    s.add_argument(
        "--timeout-sec",
        type=float,
        default=600.0,
        help="client wait timeout in seconds when --wait is set (does NOT set worker compute budget; use --max-compute-seconds)",
    )

    s = sub.add_parser(
        "jobs",
        aliases=["job"],
        help="inspect, deduplicate, and cancel queued/running tasks in hanzoai/tasks",
    )
    s.add_argument("action", nargs="?", default="list", choices=("list", "get", "dupes", "cancel"))
    s.add_argument("--namespace", default="gpu-jobs", help="hanzoai/tasks namespace (default gpu-jobs)")
    s.add_argument("--id", dest="job_id", help="job/activity id (for `jobs get` / `jobs cancel`)")
    s.add_argument("--run-id", help="optional run id (resolved from the queue when omitted)")
    s.add_argument("--active", action="store_true", help="show only non-terminal (queued/running) jobs")
    s.add_argument("--target", "--gpu", dest="target", help="filter by target machine id (e.g. dgx)")
    s.add_argument("--limit", type=int, default=20, help="maximum jobs to return (default 20)")
    s.add_argument("--reason", default="", help="audit reason recorded on cancel")
    s.add_argument(
        "--apply",
        action="store_true",
        help="with `jobs dupes`: cancel every duplicate, keeping the oldest job of each group",
    )

    s = sub.add_parser("schedule", help="manage recurring native hanzoai/tasks schedules")
    s.add_argument("action", choices=("create", "list", "describe", "trigger", "pause", "resume", "delete"))
    s.add_argument("--namespace", default="gpu-jobs", help="hanzoai/tasks namespace (default gpu-jobs)")
    s.add_argument("--id", dest="schedule_id", help="schedule id")
    s.add_argument("--interval", help="recurring interval (e.g. 30m, 2h)")
    s.add_argument("--cron", help="cron expression (e.g. '0 */2 * * *')")
    s.add_argument("--target", default="any", help="target machine id (e.g. dgx) or 'any'")
    s.add_argument("--type", dest="activity_type", default="research.tick", help="scheduled activity type")
    s.add_argument("--workflow-type", help="optional workflowType name when scheduling a workflow")
    s.add_argument("--command", help="command to run on each tick")
    s.add_argument("--campaign", help="campaign registry path")
    s.add_argument("--executor", help="executor path")
    s.add_argument("--max-compute-seconds", type=int, help="per-run compute budget in seconds")
    s.add_argument("--backend", help="required backend (CUDA, METAL, ROCM, VULKAN, CPU)")
    s.add_argument("--allow-when-busy", action="store_true", help="do not defer when machine is busy")
    s.add_argument("--paused", action="store_true", help="create schedule in paused state")
    s.add_argument("--note", default="", help="schedule or pause note")
    s.add_argument("--request-id", default="", help="idempotency request id for trigger")

    paged = ("machines", "correlate", "compare")
    for name in paged:
        sub.choices[name].add_argument("--limit", type=_positive_limit, help="maximum matching rows to return")
    for parser in dict.fromkeys((p, *sub.choices.values())):
        parser.add_argument("--json", action="store_true", help="write JSON (the default)")
        parser.add_argument("-o", "--output", choices=("json",), help="output format (default json)")

    a = p.parse_args(list(argv) if argv is not None else None)
    try:
        out = dump(run(a))
        if _CMD_ALIASES.get(a.cmd, a.cmd) in paged and a.limit is not None:
            # Preserve run census, gaps and total even when displaying only a page.
            if isinstance(out, list):
                out = out[:a.limit]
            elif isinstance(out, dict):
                for key in ("data", "rows", "rankings", "results"):
                    if isinstance(out.get(key), list):
                        out[key] = out[key][:a.limit]
    except Error as e:
        print(f"hanzo-research: {e}", file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError) as e:
        print(f"hanzo-research: {e}", file=sys.stderr)
        return 2
    try:
        json.dump(dump(out), sys.stdout, indent=1, ensure_ascii=False)
        sys.stdout.write("\n")
        sys.stdout.flush()
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0


def _build_controller(a: argparse.Namespace) -> tuple[AutonomousController, dict[str, Any] | None]:
    reg = CampaignRegistry.from_file(a.campaign) if getattr(a, "campaign", None) else None
    lin = (
        json.loads(Path(a.lineage).read_text(encoding="utf-8"))
        if getattr(a, "lineage", None)
        else None
    )
    ctrl = AutonomousController(
        ledger_dir=a.dir,
        state_dir=a.state,
        registry=reg,
        repo_dir=a.repo_dir,
        max_trials_per_objective=a.max_trials,
    )
    return ctrl, lin


def run(a: argparse.Namespace) -> Any:
    cmd = _CMD_ALIASES.get(a.cmd, a.cmd)
    if cmd == "ledger":
        limit = _validate_limit(a.limit)
        ledger = LocalResearchLedger(os.path.expanduser(a.dir))
        return _cap([x.dump() for x in ledger.query(repo=a.repo, study=a.study, historical=a.historical)], limit)
    if cmd == "opportunities":
        ledger = LocalResearchLedger(a.dir)
        ops = [
            dict(op.dump(), priority_score=op.priority_score)
            for op in ledger.opportunities.items.values()
            if a.domain is None or op.domain == a.domain
        ]
        return sorted(ops, key=lambda o: (-o["priority_score"], o["opportunity_id"]))
    if cmd == "query" and a.dir:
        limit = _validate_limit(a.limit)
        ledger = LocalResearchLedger(os.path.expanduser(a.dir))
        return _cap(
            [
                x.dump()
                for x in ledger.query_experiments(
                    study=a.study,
                    verdict=a.verdict,
                    repo=a.repo,
                    backend=a.backend,
                    search=a.search,
                    include_failures=a.include_failures,
                )
            ],
            limit,
        )
    if cmd == "failures" and a.dir:
        ledger = LocalResearchLedger(a.dir)
        return [x.dump() for x in ledger.prior_failures(a.domain)]
    if cmd == "next" and a.dir:
        ledger = LocalResearchLedger(a.dir)
        return [
            dict(op.dump(), priority_score=op.priority_score)
            for op in ledger.recommended_experiments(domain=a.domain, top_k=a.top_k)
        ]
    if cmd == "impact":
        lin = json.loads(Path(a.lineage).read_text(encoding="utf-8")) if a.lineage else {}
        tasks = [x.strip() for x in a.tasks.split(",") if x.strip()] if a.tasks else sorted(lin.keys())
        if not tasks:
            raise ValueError("impact requires --tasks or --lineage with benchmark entries")
        return impacted_benchmarks(
            tasks,
            _read_lines_arg(a.changed_paths) or [],
            lin,
            changed_artifacts=_read_lines_arg(a.changed_artifacts),
        )
    if cmd in ("tick", "loop", "controller"):
        action = a.action if cmd == "controller" else cmd
        if action == "validate":
            if not a.campaign:
                raise ValueError("controller validate requires --campaign")
            reg = CampaignRegistry.from_file(a.campaign)
            return {
                "campaign": reg.campaign,
                "objectives": len(reg.objectives),
                "protected": sum(1 for o in reg.objectives if o.protected),
                "families": sorted(reg.search_space.keys()),
            }
        ctrl, lin = _build_controller(a)
        if action == "status":
            return ctrl.status()
        if not a.executor:
            raise ValueError(f"{action} requires --executor")
        use_remote = bool(a.via_tasks or a.remote_target)
        opt_client = (
            Research(base=a.base, project=a.project, org=a.org, repo=a.repo_dir)
            if (a.base or use_remote)
            else None
        )
        if action == "tick":
            return ctrl.tick(
                executor=a.executor,
                changed_paths=_read_lines_arg(a.changed_paths),
                lineage=lin,
                changed_artifacts=_read_lines_arg(a.changed_artifacts),
                timeout_minutes=a.timeout_minutes,
                auto_sync=a.auto_sync,
                client=opt_client,
                via_tasks=a.via_tasks,
                remote_target=a.remote_target,
            )
        return ctrl.loop(
            executor=a.executor,
            max_ticks=a.max_ticks,
            budget_minutes=a.budget_minutes,
            idle_exit=a.idle_exit,
            sleep_seconds=a.sleep_seconds,
            changed_paths=_read_lines_arg(a.changed_paths),
            lineage=lin,
            changed_artifacts=_read_lines_arg(a.changed_artifacts),
            auto_sync=a.auto_sync,
            client=opt_client,
            via_tasks=a.via_tasks,
            remote_target=a.remote_target,
        )

    r = Research(base=a.base, project=a.project, org=a.org, repo=".")
    if cmd == "correlate":
        filters = {key: getattr(a, key) for key in CORRELATION_FILTERS if getattr(a, key)}
        if a.project:
            filters["project"] = a.project
        result = r.http.get("/v1/research/correlate", filters)
        _check_reply(result)
        return result
    if cmd == "cancel":
        dispatch = a.id.strip()
        if not dispatch or dispatch == "." or ".." in dispatch or not all(
            c.isascii() and (c.isalnum() or c in "._:-") for c in dispatch
        ):
            raise ValueError("invalid dispatch id")
        result = r.http.post(f"/v1/research/dispatch/{quote(dispatch, safe='')}/cancel", None)
        _check_reply(result)
        return result
    if cmd == "machines":
        return [
            m.dump()
            for m in r.list_machines(
                only_online=not a.include_offline,
                capability=a.capability,
                backend=a.backend,
                exclude_busy=a.exclude_busy,
            )
        ]
    if cmd == "dispatch":
        from .tasks import parse_targets

        try:
            parsed_cmd = json.loads(a.command)
            if isinstance(parsed_cmd, dict):
                payload: Any = parsed_cmd
            elif isinstance(parsed_cmd, list):
                payload = {"command": parsed_cmd}
            else:
                payload = {"command": a.command}
        except ValueError:
            payload = {"command": a.command}
        when_idle_only = not a.allow_when_busy
        targets = parse_targets(a.target)
        if a.fanout or not targets or len(targets) > 1 or targets[0].lower() == "any":
            return r.orchestrate_across_machines(
                payload,
                target=targets if (targets and targets[0].lower() != "any") else None,
                capability=a.capability or None,
                backend=a.backend,
                activity_type=a.activity_type,
                fanout=a.fanout,
                wait=a.wait,
                when_idle_only=when_idle_only,
                min_memory_gb=a.min_memory_gb,
                max_compute_seconds=a.max_compute_seconds,
                sandbox=a.sandbox,
                study_id=a.study_id,
                hypothesis_id=a.hypothesis_id,
                idempotency_key=a.idempotency_key,
                force_new=a.force_new,
                dry_run=a.dry_run,
                namespace=a.namespace,
                timeout_sec=a.timeout_sec,
            )
        dispatched = r.dispatch_task(
            payload,
            target=targets[0],
            activity_type=a.activity_type,
            when_idle_only=when_idle_only,
            required_backend=a.backend,
            min_memory_gb=a.min_memory_gb,
            max_compute_seconds=a.max_compute_seconds,
            client_wait_timeout_seconds=a.timeout_sec if a.wait else None,
            sandbox=a.sandbox,
            study_id=a.study_id,
            hypothesis_id=a.hypothesis_id,
            idempotency_key=a.idempotency_key,
            force_new=a.force_new,
            dry_run=a.dry_run,
            job_id=a.job_id,
            namespace=a.namespace,
        )
        if a.wait and not a.dry_run:
            from .tasks import _TERMINAL_ACTIVITY_STATES

            st_existing = str(dispatched.get("status") or dispatched.get("state") or "")
            if dispatched.get("deduplicated") and st_existing in _TERMINAL_ACTIVITY_STATES:
                return dispatched
            waited = r.wait_gpu_job(
                str(dispatched["id"]),
                run_id=str(dispatched.get("runId") or dispatched["id"]),
                namespace=a.namespace,
                timeout_sec=a.timeout_sec,
            )
            waited["worker_budget_seconds"] = dispatched.get("worker_budget_seconds")
            waited["client_wait_timeout_seconds"] = float(a.timeout_sec)
            waited["deduplicated"] = bool(dispatched.get("deduplicated", False))
            waited["existing"] = bool(dispatched.get("existing", False))
            waited["dedup_key"] = dispatched.get("dedup_key")
            if dispatched.get("dedup_reason"):
                waited["dedup_reason"] = dispatched["dedup_reason"]
            return waited
        return dispatched
    if cmd == "jobs":
        from .tasks import annotate_waiting

        if a.action == "list":
            limit = _validate_limit(a.limit)
            if limit == 0:
                return []
            return _cap(
                annotate_waiting(
                    r,
                    r.list_activities(
                        namespace=a.namespace,
                        active_only=a.active,
                        target=a.target,
                        limit=limit if limit is not None else 20,
                    ),
                ),
                limit,
            )
        if a.action == "dupes":
            return r.find_duplicate_activities(
                namespace=a.namespace,
                target=a.target,
                cancel=a.apply,
                reason=a.reason or "duplicate of an older identical active job",
            )
        if not a.job_id:
            raise ValueError(f"jobs {a.action} requires --id")
        if a.action == "cancel":
            return r.cancel_activity(a.job_id, run_id=a.run_id, reason=a.reason, namespace=a.namespace)
        return annotate_waiting(r, r.describe_activity(a.job_id, run_id=a.run_id, namespace=a.namespace))
    if cmd == "schedule":
        act = a.action
        if act == "list":
            return r.list_schedules(namespace=a.namespace)
        if not a.schedule_id:
            raise ValueError(f"schedule {act} requires --id")
        if act == "create":
            return r.create_schedule(
                a.schedule_id,
                interval=a.interval,
                cron=a.cron,
                target=a.target,
                activity_type=a.activity_type,
                workflow_type=a.workflow_type,
                command=a.command,
                campaign=a.campaign,
                executor=a.executor,
                max_compute_seconds=a.max_compute_seconds,
                when_idle_only=not a.allow_when_busy,
                required_backend=a.backend,
                paused=a.paused,
                note=a.note,
                namespace=a.namespace,
            )
        if act == "describe":
            return r.describe_schedule(a.schedule_id, namespace=a.namespace)
        if act == "trigger":
            return r.trigger_schedule(a.schedule_id, request_id=a.request_id, namespace=a.namespace)
        if act == "pause":
            return r.pause_schedule(a.schedule_id, note=a.note, namespace=a.namespace)
        if act == "resume":
            return r.resume_schedule(a.schedule_id, namespace=a.namespace)
        return r.delete_schedule(a.schedule_id, namespace=a.namespace)
    if cmd in ("sync-wal", "sync"):
        ledger = LocalResearchLedger(a.dir)
        return [rc.dump() for rc in ledger.sync_to_cloud(r)]
    if cmd == "spool":
        from .spool import Spooler

        return Spooler.drain(r, a.wal, a.cursor).dump()
    if cmd == "query":
        limit = _validate_limit(a.limit)
        return _cap(
            [
                x.dump()
                for x in r.query_experiments(
                    study=a.study,
                    verdict=a.verdict,
                    repo=a.repo,
                    backend=a.backend,
                    search=a.search,
                    include_failures=a.include_failures,
                    limit=limit,
                )
            ],
            limit,
        )
    if cmd == "failures":
        return [x.dump() for x in r.prior_failures(a.domain)]
    if cmd == "next":
        return [
            dict(op.dump(), priority_score=op.priority_score)
            for op in r.recommended_experiments(domain=a.domain, top_k=a.top_k)
        ]
    if cmd == "post":
        filed = plan(read(a.file), a.kind)
        if a.dry:
            return filed
        out: dict[str, Any] = dict(r.record(**filed))
        if a.grant or a.publishable is not None or a.trainable is not None:
            ids = [dump(x)["id"] for x in filed.get("runs", [])]
            out["granted"] = {
                i: r.grant(i, visibility=a.grant, publishable=a.publishable, trainable=a.trainable) for i in ids
            }
        return out
    if cmd in ("list", "studies", "runs"):
        w = a.what if cmd == "list" else cmd
        limit = _validate_limit(a.limit)
        if w == "runs":
            return _cap(
                r.runs(
                    id=a.id,
                    benchmark=a.benchmark,
                    system=a.system,
                    study=a.study,
                    completion=a.completion,
                    since=a.since,
                    until=a.until,
                    project=a.scope,
                    org=a.public,
                    limit=limit,
                ),
                limit,
            )
        if w == "benchmarks":
            return _cap(r.benchmarks(id=a.id, project=a.scope, limit=limit), limit)
        if w == "studies":
            return _cap(r.studies(id=a.id, project=a.scope, limit=limit), limit)
        if w == "papers":
            return _cap(r.papers(id=a.id, study=a.study, cites=a.cites, project=a.scope, limit=limit), limit)
        if w == "experiments":
            return _cap(r.query(project=a.scope, kind=a.kind, limit=limit), limit)
        if w == "artifacts":
            return _cap(r.artifacts(run=a.run, project=a.scope, limit=limit), limit)
        if w == "projects":
            return _cap(r.projects(), limit)
        return r.totals(project=a.scope)
    if cmd == "status":
        return _status(r, a)
    if cmd == "get":
        if a.public and a.kind != "run":
            raise ValueError("--public reads runs only")
        if a.kind == "run":
            return r.get_run(a.id, org=a.public)
        if a.kind == "benchmark":
            return r.get_benchmark(a.id)
        rows: list[Any] = list(r.studies(id=a.id)) if a.kind == "study" else list(r.papers(id=a.id))
        if not rows:
            raise Error(f"no canonical {a.kind} {a.id!r}", 404)
        return rows[0]
    if cmd == "grant":
        if a.visibility is None and a.publishable is None and a.trainable is None:
            raise ValueError("grant needs --visibility, --publishable or --trainable")
        if a.sha256:
            return {a.sha256: r.grant(sha256=a.sha256, visibility=a.visibility)}
        if not a.ids:
            raise ValueError("grant needs run ids or --sha256")
        return {i: r.grant(i, visibility=a.visibility, publishable=a.publishable, trainable=a.trainable) for i in a.ids}
    if cmd == "retract":
        return r.retract(a.id, a.why)
    if cmd == "compare":
        return r.compare(a.a, a.b)
    if cmd == "provenance":
        return capture(
            repo=a.repo,
            model=a.model,
            weights=a.weights,
            device=a.device,
            dtype=a.dtype,
            packages=a.package,
            gpu=not a.no_gpu,
        )
    arena = Arena(transport=r.http)
    bench = a.benchmark or "gpqa_diamond"
    if a.what == "catalog":
        return arena.catalog()
    if a.what == "leaderboard":
        return arena.leaderboard(bench)
    if a.what == "claims":
        return arena.claims(
            benchmark=a.benchmark, model=a.model, provider=a.provider, source=a.source, protocol=a.protocol, org=a.owner
        )
    if a.what == "history":
        return arena.history(bench, a.model)
    if a.what == "compare":
        if len(a.models) != 2:
            raise ValueError("arena compare needs two model ids")
        return arena.compare(a.models[0], a.models[1], bench)
    return arena.presets()


if __name__ == "__main__":
    sys.exit(main())
