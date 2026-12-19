# hanzo-gen

Python conformance sketch of the [hanzoai/gen](https://github.com/hanzoai/gen) harness kernels. Users run the `hanzo` CLI; this package exists so the Python side of the estate meets the same contract as the Rust one.

The contract is `spec/` in hanzoai/gen: JSON schemas and golden fixtures for the step budget and run caps, retry and SSE reassembly, eval suites and grading, sealed receipts and sample provenance, the selection/report split, Wilson and exact McNemar with refusals, RecursiveSI seals and analysis, the autopilot cache key and decontamination, and the checkpoint pin. This package vendors it under `hanzo_gen/spec/` (`ORIGIN` names the gen commit) and pins it by hash in `hanzo_gen/spec.py`.

```
uv run --package hanzo-gen pytest pkg/hanzo-gen
```

Syncing a new spec: copy gen's `spec/` over `hanzo_gen/spec/`, write the gen commit to `spec/ORIGIN`, set `PINNED_DIGEST` to `python -c "from hanzo_gen import spec; print(spec.digest())"`, and make the tests pass again. `python check_origin.py` (CI runs it) fetches `spec/DIGEST` at the ORIGIN commit from GitHub and fails unless it equals the vendored digest.

Everything here is a sketch of the Rust code. It never runs a model: outcomes come from `hanzo gen rsi run` against a verified engine.
