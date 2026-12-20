"""The cloud makes every number that measures a model; no generated operation files one.

`pkg/hanzoai/cloud` is a projection of the cloud's API document. The writes in
`scripts/withheld.txt` carry a score, a value, a count, a confidence or a fitness from the
caller, or are the one way a run is started (`hanzo_research.eval`), so the client sends none of
them. `scripts/generate.sh` removes them from the document before the generator reads it; this
test holds the generated tree to the same list.
"""

from __future__ import annotations

import re
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = ROOT / "pkg" / "hanzoai" / "cloud" / "api"

# The one list: scripts/withheld.txt, the file scripts/generate.sh prunes the document with.
_spec = importlib.util.spec_from_file_location("withhold", ROOT / "scripts" / "withhold.py")
assert _spec and _spec.loader
withhold = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(withhold)
WITHHELD = withhold.withheld()

CALL = re.compile(r"method='(\w+)',\s*resource_path='([^']+)'")


def operations() -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for source in sorted(API.glob("*_api.py")):
        found.update((m.upper(), p) for m, p in CALL.findall(source.read_text(encoding="utf-8")))
    return found


def test_the_scan_reads_the_generated_calls():
    ops = operations()
    assert len(ops) > 1000, f"only {len(ops)} operations read: the call format changed"
    assert ("POST", "/v1/research/studies") in ops
    assert ("GET", "/v1/research/runs") in ops


def test_no_generated_operation_files_a_number_the_cloud_makes():
    back = sorted(WITHHELD & operations())
    assert not back, f"the generated client carries a write of a number the cloud alone makes: {back}"


def test_the_list_names_the_writes_the_cloud_deleted_and_the_ones_it_refuses():
    assert {("POST", "/v1/benchmark/claims"), ("POST", "/v1/benchmark/claims/promote"), ("POST", "/v1/benchmark/attempts")} <= WITHHELD
    assert {("POST", "/v1/research/runs"), ("POST", "/v1/research/experiments"), ("POST", "/v1/eval/scores")} <= WITHHELD
    assert all(method in {"POST", "PUT", "PATCH"} for method, _ in WITHHELD), "a read is never withheld"


def test_the_document_the_generator_reads_carries_none_of_them():
    document = {
        "paths": {
            "/v1/research/runs": {"get": {"operationId": "get_research_runs"}, "post": {"operationId": "post_research_runs"}},
            "/v1/eval/scores": {"post": {"operationId": "post_eval_scores"}},
            "/v1/research/studies": {"post": {"operationId": "post_research_studies"}},
        }
    }
    assert withhold.prune(document) == 2
    assert set(document["paths"]) == {"/v1/research/runs", "/v1/research/studies"}
    assert set(document["paths"]["/v1/research/runs"]) == {"get"}, "a read of the same path stays"
    assert withhold.prune(document) == 0, "pruning is idempotent"
    renamed = {"paths": {"/v1/research/candidates/{ref}/qualify/": {"post": {}}, "/v1/research/claims/{claim}/replicate": {"post": {}}}}
    assert withhold.prune(renamed) == 2, "a parameter spelled another way, or a trailing slash, is the same operation"
    assert renamed["paths"] == {}
    assert withhold.prune({"paths": {}}) == 0, "an entry the cloud already removed is not an error"


def test_a_malformed_entry_stops_the_generation():
    for bad in ("POST research/runs", "FETCH /v1/research/runs", "/v1/research/runs"):
        try:
            withhold.withheld(bad)
        except SystemExit as e:
            assert "withheld.txt" in str(e)
        else:
            raise AssertionError(f"{bad!r} was accepted")


def test_generate_sh_hands_the_generator_only_the_pruned_document():
    script = (ROOT / "scripts" / "generate.sh").read_text(encoding="utf-8")
    assert "scripts/withhold.py" in script
    assert '--spec "$DOCUMENT"' in script
    assert '--spec "$SPEC"' not in script, "the unpruned document must not reach the generator"


def operation_id(method: str, path: str) -> str:
    """The id the cloud's document gives an operation: `post_research_candidates_by_id_qualify`."""
    parts = ["by_id" if seg == "{id}" else seg.replace("-", "_") for seg in path.removeprefix("/v1/").split("/")]
    return "_".join([method.lower(), *parts])


def test_the_tools_catalog_offers_none_of_them():
    import json

    catalog = json.loads((ROOT / "pkg" / "hanzo-tools-api" / "hanzo_tools" / "api" / "catalog.json").read_text(encoding="utf-8"))
    offered = {op for group in catalog.values() for op in group["ops"]}
    assert "get_benchmark_catalog" in offered, "the catalog format changed"
    back = sorted(offered & {operation_id(m, p) for m, p in WITHHELD})
    assert not back, f"the tools catalog offers a write of a number the cloud alone makes: {back}"
