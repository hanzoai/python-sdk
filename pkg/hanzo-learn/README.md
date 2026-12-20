# hanzo-learn — RSI Alpha Continuous Learning Core

Production-grade continuous learning runtime for Hanzo AI:

- **Native HMEM 2.0 Store (`HMEMStore`)**: SQLite-backed ACID store with 4 strict scopes (`project`, `user`, `organization`, `semantic`), fail-closed tenant isolation (`org_id`, `user_id`, `project_id`), and content-addressed version snapshots with one-click rollback.
- **Immutable Safety Boundary (`SafetyBoundaryGuard`)**: Hard-coded, frozen policy boundary enforcing explicit user consent, tenant isolation, resource ceilings, and independent promotion gates that models and agents cannot mutate.
- **Kai Governance Engine (`KaiGovernanceEngine`)**: Proof-verified skill acquisition, automatic expiration & API/dependency invalidation, provenance-aware conflict resolution with quarantine, and selective retrieval optimizing `ΔSuccess / ΔCompute`.
- **Adaptive Recovery Controller (`AdaptiveRecoveryController`)**: Feature-flagged (`FeatureFlags.rsi_alpha`) difficulty-aware loop and premature-stop detection with bounded direct-mode switching, presence penalty ramping, and budget escalation.
- **Portable Encrypted Checkpoints (`.hmempkg`)**: AES-256-GCM AEAD (with HKDF-SHA256 key derivation + authenticated header AAD + SHA-256 content manifests, plus a stdlib-safe Encrypt-then-MAC fallback), tamper detection, key verification, and cross-tenant rejection.
- **Authorized Idle-Compute Budget & Hardware Probe (`HardwareProbe`, `IdleComputeBudgetManager`)**: Explicit opt-in consent, configurable ceilings, and platform qualification for Apple Silicon (`Metal`/`MLX`), NVIDIA (`CUDA`), and AMD (`ROCm`).
- **Cloud Control-Plane Client (`CloudLearningClient`)**: Zero-dependency stdlib HTTP client for all 9 Hanzo Cloud `/v1/learning` routes (`status`, `policy`, `skills`, `skills/invalidate`, `checkpoints`, `checkpoints/export`, `checkpoints/rollback`, `reset`) with fail-closed `SafetyBoundaryViolation` enforcement.

## Install

```bash
pip install hanzo-learn              # core + CloudLearningClient (zero runtime deps)
pip install "hanzo-learn[crypto]"    # adds native AES-256-GCM via cryptography
```

## Cloud Python API

```python
from hanzo_learn import CloudLearningClient

client = CloudLearningClient("https://api.hanzo.ai")  # reads HANZO_API_TOKEN
status = client.get_status()                          # default-off: consent_enabled=False
skills = client.list_skills()
checkpoints = client.list_checkpoints()
```

## CLI

```bash
# Local HMEM 2.0 store
hanzo-learn status --org acme --user alice --project app
hanzo-learn skills list --org acme --user alice --project app
hanzo-learn export --output state.hmempkg --passphrase "$KEY"
hanzo-learn inspect --package state.hmempkg --passphrase "$KEY"
hanzo-learn import --package state.hmempkg --passphrase "$KEY"
hanzo-learn rollback --steps 1
hanzo-learn reset --scope project
hanzo-learn budget --probe

# Remote Hanzo Cloud `/v1/learning` control plane (uses HANZO_API_TOKEN)
hanzo-learn --remote status --json
hanzo-learn --remote consent --opt-in --scope project --scope semantic --rsi-alpha
hanzo-learn --remote skills list --json
hanzo-learn --remote export --output cloud.hmempkg
hanzo-learn --remote reset --confirm
```

Also exposed via `hanzo learn <subcommand>` (which automatically forwards your active `hanzo auth` IAM bearer token when `--remote` or `--api-base` is passed) and `hanzo-py learn <subcommand>`.
