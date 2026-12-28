# hanzo-research

Use `hanzo-research machines` to inspect available workers. A target name resolves to one
opted-in device from `/v1/devices`. Queue names contain that registry ID. Ambiguous names
fail before submission. Use `jobs submit --pool dgx,evo,isis,ra` with a backend, a memory
budget, a compute limit and a stable idempotency key for one bounded job. A pool needs
a recent heartbeat with matching architecture, capacity and any requested identity pins.
The selected worker rechecks the request at claim time. Submit benchmark evaluations
through Cloud Eval, which owns the sealed items and grading.

Run a benchmark on Hanzo's cloud and read what it scored (`/v1/eval`), and read the research
plane (`/v1/research`) and the benchmark arena (`/v1/benchmark`). A scored run has one
producer, the eval service: it picks the items, sends them to a worker, grades the answers and
files the run in the ledger on its own clock. This client can name a benchmark, a model, arms
to pair it with and how many items; it has no parameter that takes a score, an item, an
expected answer, a completion or a time. `capture()` records what it takes to repeat a
measurement: the harness commit, the model and its weights' SHA-256, the host, CPU and GPU,
the device and dtype, the Python and package versions, the date. The Python peer of the Rust crate
`hanzo-research` (hanzoai/ml): the same wire records, the same RFC 8785 digests, the same
lineage and WAL records. Standard library only, plus `hanzo-login` (itself standard library
only), the one place a Hanzo tool learns who it acts as.

```bash
pip install hanzo-research        # or: uv run --with hanzo-research python eval.py
```

The credential is `HANZO_API_KEY`, else what `hanzo auth token` prints (the CLI at
`~/.local/bin/hanzo`, never one found on `PATH`; a CLI token is fetched again when it
expires), else the legacy `apiKey` in `~/.hanzo/config.json`, last. Authentication and org
authorization belong solely to Hanzo IAM and `api.hanzo.ai`: the client sends
`Authorization: Bearer <token>`, plus `X-Org-Id` when `org=` / `--org` / `HANZO_ORG_ID` is
set and `X-Project-Id` when `project=` / `--project` / `RESEARCH_PROJECT` is set, and never
inspects JWT claims client-side (only refusing plain http to remote hosts and non-ASCII header
bytes).

## Worked example

Run a benchmark on the cloud, read the scored run the ledger filed, make it public, read it back.

```python
from hanzo_research import Research, eval

run = eval.run("gpqa-diamond", "zen7", arms=["claude-sonnet"], n=100)  # POST /v1/eval/runs, then poll
print(run.status, run.arms[0].accuracy, run.pair.p)

r = Research()
filed = r.get_run(run.arms[0].run)  # the run the eval service filed, on its clock
r.grant(filed.id, visibility="public", publishable=True)
back = r.get_run(filed.id, org=r.org)  # the public read: no credential
print(back.completion, back.measure("all", "accuracy").value)
```

`eval.run(benchmark, model, arms=None, n=None, candidate=None, hypothesis=None, study=None, key=None, wait=True)`
is `POST /v1/eval/runs` on your own credential, billed to your org, then `GET
/v1/eval/runs/{id}` until the run is `done`, `partial` or `failed` (`wait=False` answers
the id and status at once; `eval.get(id)` reads one run; `poll` and `timeout` are opt-in, no
default limit). `model` is arm a; the first of `arms` is the contrast, arm b, and the rest are
reported beside them, each a catalog model name, at most six arms in all. `candidate` and
`hypothesis` are `sha256:<hex>` ids of records the ledger holds, `study` is a lineage's slug and
`key` is an `Idempotency-Key`: the same key answers the run it started. The answer carries each
arm's counts, its Wilson interval, the SHA-256 of the identity that served it (`served`), the
ledger's run id and receipt for the arm (`run`, `receipt`), and the exact McNemar pair with the
paired delta (`pair`). Never an item, a prompt, an expected answer or a completion.

`completion` is the server's: `complete` only when `answered == questions` and `ended` is
set; `partial`, `inconsistent` or `unknown` otherwise. A model's weights are named by
`capture(model="kai-1.3", weights="/models/kai-1.3", device="cuda", dtype="bf16")`, which hashes a
file, or a directory: one holding `SHA256SUMS` is checked against it (every file listed and
matching, none unlisted) and named by that file's digest, as a Kai release is pinned; any
other is digested as its `sha256sum` listing. A dirty harness tree is recorded with the SHA-256 of
`git diff HEAD` and the contents of the untracked files; a git that fails records `unknown`,
never clean. The record is provenance for an artifact, never a run.

## The research plane: `Research`

| call | route |
|---|---|
| `eval.run(benchmark, model, arms=, n=, candidate=, hypothesis=, wait=True)`, `eval.get(id)` | `POST /v1/eval/runs`, `GET /v1/eval/runs/{id}`: the cloud picks the items, runs and grades them, and files the run |
| `record(benchmarks=, studies=, papers=)` | `POST /v1/research/{benchmarks,studies,papers}`, one batch a non-empty kind, in that order: `{"benchmarks": [...]}`. A run is never filed: the server refuses it |
| `benchmarks(id=, project=)`, `get_benchmark(id)` | `GET /v1/research/benchmarks` |
| `runs(id=, key=, benchmark=, system=, study=, completion=, since=, until=, project=)` | `GET /v1/research/runs`: your org's runs, private ones included, with the completion census and the fields runs leave unstated |
| `get_run(id, project=)` | one canonical run in a project of your org (default the client's: an id is unique only within a project) |
| `runs(org=...)`, `get_run(id, org=...)` | the same route with `?org=` and no credential: that org's public runs |
| `studies(...)`, `papers(..., cites=)` | `GET /v1/research/{studies,papers}` |
| `compare(a, b)` | `GET /v1/research/compare`: the reasons the two runs may not be compared, the config they differ in, the deltas |
| `grant(id, visibility=, publishable=, trainable=)`, `grant(sha256=, visibility=)` | `POST /v1/research/grants`: on every version of the id; a write is always private until this |
| `revise(record)` | a benchmark, study or paper as a new version marked `corrected` (a new version lands private) |
| `retract(record, why)` | a new version marked `retracted`: the id leaves every listing, earlier versions stay |
| `ingest`, `query`, `totals`, `projects`, `experiment(...)` | the experiment plane: `/v1/research/{experiments,totals,projects}` |
| `upload_artifact`, `upload_json_artifact`, `artifacts`, `get_artifact` | `/v1/research/artifacts[/<sha256>]`: `snapshot` or `report` bytes, addressed by the server's hash |
| `url(run_id, org=)` | the public read address of one run: the `source` a claim cites |

Every write is a batch of at most 20,000 and is idempotent by content: the same record
again records nothing. A mapping is sent as given. A
refusal raises `Denied` (401, 403), `Missing` (404), `Invalid` (400, 409, 422), `Limited`
(413, 429) or `Unavailable` (502 to 504, no answer), each carrying the server's own
sentence; a 503 is asked again after 2, 4 and 8 seconds. A NaN or infinity never leaves:
`json` refuses it before the request.

## A measurement's key

A run's `key` is the SHA-256 of what decides its number: benchmark, split, system, version,
k, temperature, max_tokens, embedder, reader and the four digests (`IDENTITY`), and nothing
about who ran it, when, or at which commit. The server derives it on every run and filters on
it; `key(run)` computes the same bytes, and `r.runs(key=key(identity))` lists every run of that
measurement. Whether a measurement exists already is a read; making one is `eval.run`.

## The arena: `Arena` (or `Research().arena`)

| call | route |
|---|---|
| `catalog()` | `GET /v1/benchmark/catalog` |
| `leaderboard(benchmark)` | `GET /v1/benchmark/leaderboard`: each model's measured score (its latest run) beside a published claim. Only claims a SuperAdmin wrote under org `admin`, and public, reach it. |
| `claims(benchmark=, model=, provider=, source=, protocol=, org=)` | `GET /v1/benchmark/claims`: every org's public claims, labelled, and your org's private ones |
| `history(benchmark, model=)`, `compare(a, b, benchmark=)` | `GET /v1/benchmark/{history,compare}`: read the arena's per-item attempts plane, not the research runs |
| `presets()`, `post_preset(preset)` | `GET/POST /v1/benchmark/presets`: validated and echoed as `enso-<name>`, not stored |
| `post_run(benchmarks, model)` | `POST /v1/benchmark/runs`: per benchmark, the model's latest run the arena holds, or that nothing was queued (the arena has no executor); spends nothing |

## The command

`hanzo-research` (or `python -m hanzo_research`); every answer is JSON on stdout.

```bash
hanzo-research eval run gpqa-diamond --model zen7 --arm claude-sonnet --n 100   # the cloud scores; waits
hanzo-research eval run gpqa-diamond --model zen7 --no-wait   # {"id", "status"}
hanzo-research eval get RUN_ID                                # one eval run as the service reads it
hanzo-research post defs.jsonl                                # a benchmark definition per line
hanzo-research post plan.json                                 # {"benchmarks": [...], "studies": [...], "papers": [...]}
hanzo-research post plan.json --dry                           # print the bodies, file nothing
hanzo-research runs --benchmark demo.sha256 --limit 20
hanzo-research runs --public hanzo                            # hanzo's public runs, no credential
hanzo-research runs --id demo.sha256-16mib-cpu-dgx --public hanzo
hanzo-research status RUN_OR_STUDY_OR_JOB_ID                  # {"kind": ..., "id": ..., "data": ...}
hanzo-research grant RUN_ID ... --visibility public --publishable
hanzo-research compare RUN_A RUN_B
hanzo-research provenance --model kai-1.3 --weights /models/kai-1.3 --device cpu
hanzo-research arena leaderboard --benchmark gpqa_diamond
hanzo-research studies --limit 20                             # also `benchmarks`, `papers`, `experiments`, `artifacts`, `projects`, `totals`
hanzo-research ledger --limit 20                              # the evidence ledger in the cloud (`/v1/research/evidence`)
hanzo-research sync --dir ~/.hanzo/research                   # file the local write-ahead ledger to the cloud
hanzo-research machines --limit 20                            # {"count": N, "data": [...]}
hanzo-research jobs --limit 20                                # {"namespace", "count", "data": [...]}; `jobs dupes`, `jobs cancel --id`
hanzo-research jobs submit --target dgx --command "uv run eval.py"   # queue a command on a linked machine
hanzo-research schedule list                                  # recurring jobs: create, describe, trigger, pause, resume, delete
hanzo-research dispatch --kind bench --repo hanzoai/cli --command "cargo test" --budget-micro-usd 500000
hanzo-research cancel DISPATCHED_JOB_ID                       # end a dispatched job
hanzo-research query --dir ~/.hanzo/research --search "32k gb10"
hanzo-research failures --dir ~/.hanzo/research --domain bitcos
hanzo-research next --dir ~/.hanzo/research --limit 5
hanzo-research impact --lineage bench_lineage.json --changed-paths changed.txt
hanzo-research tick --dir ~/.hanzo/research --campaign campaigns/ml_kernels_and_quant.json --executor scripts/ml_research_executor.py
hanzo-research loop --dir ~/.hanzo/research --campaign campaigns/ml_kernels_and_quant.json --executor scripts/ml_research_executor.py --max-ticks 10 --budget-minutes 60 --idle-exit
hanzo-research spool --wal ~/.hanzo/research/wal/wal.jsonl --cursor ~/.hanzo/research/wal/cursor.json
```

`runs`, `status`, `ledger`, `machines`, `jobs`, `dispatch` and `cancel` mean what they mean in `hanzo science` and the
hanzo-mcp `research` tool: `dispatch` is the managed Science job, `ledger` the cloud evidence, `jobs` the GPU queue.
`--json` is accepted everywhere (JSON is the only format). A word that is no verb is refused in one line that
names the right one: ``hanzo-research: no verb `get`; use `status`. Verbs: ...``.

It is not `hanzo research`: the `hanzo` command is the native CLI, and no Python package
in this workspace may install one.

## Records beside the API

- `canonical.canonicalize(value)`, `canonical.digest(value)`: RFC 8785 bytes and their
  SHA-256, equal to the crate's `rfc8785_canonicalize`/`rfc8785_digest` on every string,
  integer within 2^53 and float from 1e-6 to 1e21. Past that the crate writes Rust's
  `Display` (`1e21` as 22 digits, `-0.0` as `-0`), which is not RFC 8785; this package
  writes the RFC's `1e+21` and `0`. `tests/vectors/rust.json` holds the crate's own output.
- `lineage`: `DataPurpose`, `LineagePolicy` (a child never less restrictive than a parent),
  `ContaminationError`, `verify_promotion_eligibility`, and the crate's evidence records
  (`EnvironmentV1`, `GateSpec`, `Claim`, `TeacherInteraction`, `PairEvidence`,
  `DeterminismReport`, `ArtifactRef`, `ResearchEvent`), each with the crate's digest.
- `wal.ResearchWal`: an fsynced, hash-chained event log with `<wal>.lock` `flock` concurrency,
  torn-tail crash mending, interior-tamper rejection, and `append_idempotent`. `spool.Spooler`
  drains WAL events to `/v1/research/evidence` with `Idempotency-Key` deduplication.
- `lease.CloudLeaseManager`: cross-machine leases backed by `/v1/research/evidence` with
  monotonic server `version` fencing tokens, stale reclamation, and immediate release.
- `protocol`: HIP-1403 `HypothesisRecord`, `CounterEvidence`, `ResearchBudget`,
  `research_yield`, `successor_research_lift`, `ExperimentRecordV2` (`dedup_key()`),
  `LocalResearchLedger` (dual-plane sync + SHA-256 artifact read-back verification), and
  `OpportunityQueue`.
- `transfer`: automatic 4-axis transfer hypothesis generator (`generate_transfer_hypotheses`
  across model scale, sequence length, GPU backend, and workload regime) plus dead-end
  mechanism-fix routing on refutations.
- `testing` & `controller`: anytime-valid progressive A/B screening (`ProgressiveAbRunner`
  with per-look checkpoint resume), Beta-Binomial/mixture-SPRT `paired_accuracy_look` +
  `power_analysis`, dependency-scoped `impacted_benchmarks`, and `AutonomousController`
  (`tick` / `loop`, including `--via-tasks --remote-target dgx`).
- `tasks`: native `hanzoai/tasks` scheduling and linked-machine (`hanzod` / `hanzo link` /
  `evo` / `dgx`) orchestration (`list_machines` merging `/v1/fleet/workers` and
  `/v1/agent/targets`, `dispatch_task`, `orchestrate_across_machines` with `--target evo,dgx`
  72h durable queuing and `--fanout`, busy deferral `release_gpu_job`, SSE event-driven
  `wait_gpu_job` via binary ZAP v2 (`/v1/zap` + `/v1/ws`), and `create_schedule` / `list_schedules` /
  `describe_schedule` / `trigger_schedule` / `pause_schedule` / `resume_schedule` /
  `delete_schedule`).

## Tests

```bash
uv run --no-project --with pytest pytest pkg/hanzo-research -k "not live"   # offline + protocol
uv run --no-project --with pytest pytest pkg/hanzo-research -m integration  # api.hanzo.ai, no credential
```
