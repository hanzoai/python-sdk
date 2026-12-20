# hanzo-wsp

Model-agnostic Python SDK providing full API parity with Hanzo's native Rust `gen wsp` harness, `surgical-1by1-autopilot-v1`, and `RecursiveSI v1`.

Zero required runtime dependencies (pure Python standard library; optional `numpy` acceleration when installed).

```bash
pip install hanzo-wsp
# optional numpy acceleration:
pip install "hanzo-wsp[numpy]"
```

## Modules

### 1. `hanzo_wsp.wsp` — 12 Sub-Second Weight-Space Primitives + Weight Oracle + Atomic Rollback

- `dominant_layer_prefix`: localize the dominant layer prefix carrying task/residual signal
- `contrast_residual_profile`: compute per-layer contrastive residual directions & Fisher separability
- `residual_rank1_edit`: bounded norm-certified rank-1 projection edits
- `linearized_swiglu_steer`: first-order linearized steering through gated SwiGLU blocks
- `nullspace_projected_edit`: **Neural Edit** — exact nullspace projection $P_{\text{null}}(C_{\text{align}})$ with optional Fisher weighting and certified alignment leak `< 1e-12`
- `gdn_timescale_tune`: Gated DeltaNet / SSM recurrence decay tuning to target memory half-life
- `moe_expert_attribute_and_shard`: MoE router attribution, load-balance diagnostics, and deterministic shard packing
- `weight_oracle_diagnostics`: 17 static spectral and backdoor/trojan probes directly from weights
- `analytical_scale_migrate`: exact SmoothQuant-style invariance-preserving channel scale migration
- `dead_neuron_certify_prune`: certified dead-neuron pruning with exact output perturbation upper bound
- `block_2_4_obs_prune`: structured 2:4 (or general $N:M$) Optimal Brain Surgeon block pruning
- `rope_positional_kernel`: analytical RoPE frequency synthesis (`standard`, `linear`, `ntk`, `yarn`)
- `inspect_delta_patch`: canonical delta inspection and SHA-256 patch verification
- `AtomicRollbackStore`: transactional weight snapshots with atomic commit/rollback and digest verification
- `mcp_tool_schemas`: JSON Schema MCP tool definitions for every primitive

### 2. `hanzo_wsp.autopilot` — `surgical-1by1-autopilot-v1`

- `SurgicalAutopilot`: 6-step surgical 1-by-1 state machine (`DIAGNOSE` -> `DECONTAMINATE` -> `SURGICAL_EDIT` -> `EVALUATE_CACHED` -> `GATE_AND_ROLLBACK` -> `RECORD_AND_PUBLISH`)
- `EvalCache`: 7-tuple SQLite cache `(model_sha, patch_sha, benchmark_id, split, prompt_digest, seed, harness_version)` with automatic invalidation on any tuple change
- `DecontaminationGuard`: lexical 13-gram overlap + semantic TF-IDF cosine (`< 0.55`) guard
- `WatermarkSubmissionGate`: `K=5` watermark patience + held-out `P_reserved` `SUBMIT`/`WITHDRAW` gate
- `HanzoScienceClient` & helpers: `register_expected_runs`, `dispatch_fleet_job` (`/v1/workflow/namespaces/gpu-jobs/activities`), `upload_artifact` (base64 to `/v1/research/artifacts`). The autopilot files no run: a run is made by the eval service, never by a caller

### 3. `hanzo_wsp.recursive_si` — `RecursiveSI v1` Model-Agnostic SDK

- All 6 canonical tracks: `RSI-Code`, `RSI-Enterprise`, `RSI-Science`, `RSI-Agent`, `RSI-Engine`, `RSI-Transfer`
- All 6 ablation arms: `A0_BASE`, `A1_PROMPT_ONLY`, `A2_SCAFFOLD_ONLY`, `A3_WEIGHTS_ONLY`, `A4_WEIGHTS_PLUS_SCAFFOLD`, `A5_FULL_RECURSIVE`
- Statistical & efficiency metrics: exact `paired_mcnemar` `p`-value, `wilson_ci95`, `$/pp`, `kWh/pp`, `GPU-hr/pp`
- Model-weight vs system-level gain attribution (`attribute_gain`)
- Tamper-evident verifier sealing (`seal_verifier`, `verify_seal`) enforcing `hanzo-vm` or `local-sandbox` and explicitly rejecting `docker`/`runc`

## CLI

```bash
hanzo-wsp mcp-schemas
hanzo-wsp tracks
hanzo-wsp arms
```
