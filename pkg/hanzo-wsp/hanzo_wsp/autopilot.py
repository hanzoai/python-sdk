"""Surgical 1-by-1 Autopilot (``surgical-1by1-autopilot-v1``) Client & Runner.

100% model-agnostic Python parity for native Rust ``gen`` surgical autopilot:
    - 6-step surgical 1-by-1 state machine (``SurgicalAutopilot``)
    - 7-tuple SQLite ``EvalCache`` with exact key invalidation
    - Lexical (13-gram) + Semantic (TF-IDF cosine < 0.55) ``DecontaminationGuard``
    - ``K=5`` watermark + ``P_reserved`` ``SUBMIT`` / ``WITHDRAW`` ``WatermarkSubmissionGate``
    - Official Hanzo Science client helpers:
        * ``register_expected_runs``
        * ``dispatch_fleet_job`` (``/v1/workflow/namespaces/gpu-jobs/activities``)
        * ``upload_artifact`` (base64 -> ``/v1/research/artifacts``)
        * ``record_run`` (with ``evidence_refs`` -> ``/v1/research/runs``)
"""

from __future__ import annotations

import os
import re
import json
import math
import time
import base64
import hashlib
import sqlite3
from enum import Enum
from typing import Any, Literal, Mapping, Callable, Iterable, Sequence
from pathlib import Path
from collections import Counter
from dataclasses import field, asdict, dataclass
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import quote, urlsplit

from .wsp import (
    DeltaPatchReport,
    AtomicRollbackStore,
    inspect_delta_patch,
    weight_oracle_diagnostics,
)
from ._linalg import Matrix, to_matrix, clone_matrix, matrix_digest, canonical_digest

__all__ = [
    "AUTOPILOT_SCHEMA_VERSION",
    "DEFAULT_API_BASE",
    "AutopilotStep",
    "EvalCacheKey",
    "EvalCacheEntry",
    "EvalCache",
    "DecontaminationVerdict",
    "DecontaminationGuard",
    "GateDecision",
    "WatermarkSubmissionGate",
    "SurgicalCandidate",
    "StepRecord",
    "AutopilotRunResult",
    "SurgicalAutopilot",
    "HanzoScienceClient",
    "register_expected_runs",
    "dispatch_fleet_job",
    "upload_artifact",
    "record_run",
]

AUTOPILOT_SCHEMA_VERSION = "surgical-1by1-autopilot-v1"
DEFAULT_API_BASE = "https://api.hanzo.ai"

_TOKEN_RE = re.compile(r"[a-z0-9]+")


# ---------------------------------------------------------------------------
# 1. 7-tuple SQLite EvalCache
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EvalCacheKey:
    """Canonical 7-tuple cache key; changing any field invalidates the cache entry."""

    model_sha: str
    patch_sha: str
    benchmark_id: str
    split: str
    prompt_digest: str
    seed: int
    harness_version: str

    def as_tuple(self) -> tuple[str, str, str, str, str, int, str]:
        return (
            self.model_sha,
            self.patch_sha,
            self.benchmark_id,
            self.split,
            self.prompt_digest,
            int(self.seed),
            self.harness_version,
        )

    def digest(self) -> str:
        return canonical_digest(list(self.as_tuple()))


@dataclass(frozen=True)
class EvalCacheEntry:
    cache_key: str
    key: EvalCacheKey
    score: float
    metrics: dict[str, Any]
    created_at: float


class EvalCache:
    """Persistent SQLite evaluation cache keyed by the exact 7-tuple ``EvalCacheKey``."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._db_path = str(db_path)
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._db_path)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS eval_cache (
                cache_key TEXT PRIMARY KEY,
                model_sha TEXT NOT NULL,
                patch_sha TEXT NOT NULL,
                benchmark_id TEXT NOT NULL,
                split TEXT NOT NULL,
                prompt_digest TEXT NOT NULL,
                seed INTEGER NOT NULL,
                harness_version TEXT NOT NULL,
                score REAL NOT NULL,
                metrics_json TEXT NOT NULL,
                created_at REAL NOT NULL
            )
            """
        )
        self._conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_eval_cache_tuple
            ON eval_cache (model_sha, patch_sha, benchmark_id, split, prompt_digest, seed, harness_version)
            """
        )
        self._conn.commit()
        self.hits = 0
        self.misses = 0

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> EvalCache:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def get(self, key: EvalCacheKey) -> EvalCacheEntry | None:
        digest = key.digest()
        row = self._conn.execute(
            """
            SELECT cache_key, model_sha, patch_sha, benchmark_id, split,
                   prompt_digest, seed, harness_version, score, metrics_json, created_at
            FROM eval_cache
            WHERE cache_key = ?
            """,
            (digest,),
        ).fetchone()
        if row is None:
            self.misses += 1
            return None
        # Double-verify exact 7-tuple equality against hash collision
        stored_key = EvalCacheKey(
            model_sha=row[1],
            patch_sha=row[2],
            benchmark_id=row[3],
            split=row[4],
            prompt_digest=row[5],
            seed=int(row[6]),
            harness_version=row[7],
        )
        if stored_key != key:
            self.misses += 1
            return None
        self.hits += 1
        return EvalCacheEntry(
            cache_key=row[0],
            key=stored_key,
            score=float(row[8]),
            metrics=json.loads(row[9]),
            created_at=float(row[10]),
        )

    def put(
        self,
        key: EvalCacheKey,
        score: float,
        metrics: Mapping[str, Any] | None = None,
    ) -> EvalCacheEntry:
        if not math.isfinite(score):
            raise ValueError(f"EvalCache refuses non-finite score: {score}")
        digest = key.digest()
        now = time.time()
        payload = dict(metrics or {})
        self._conn.execute(
            """
            INSERT OR REPLACE INTO eval_cache (
                cache_key, model_sha, patch_sha, benchmark_id, split,
                prompt_digest, seed, harness_version, score, metrics_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                digest,
                key.model_sha,
                key.patch_sha,
                key.benchmark_id,
                key.split,
                key.prompt_digest,
                int(key.seed),
                key.harness_version,
                float(score),
                json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False),
                now,
            ),
        )
        self._conn.commit()
        return EvalCacheEntry(
            cache_key=digest,
            key=key,
            score=float(score),
            metrics=payload,
            created_at=now,
        )

    def invalidate(
        self,
        *,
        model_sha: str | None = None,
        patch_sha: str | None = None,
        benchmark_id: str | None = None,
        split: str | None = None,
        prompt_digest: str | None = None,
        seed: int | None = None,
        harness_version: str | None = None,
    ) -> int:
        """Delete entries matching all provided tuple fields; returns count deleted."""
        clauses: list[str] = []
        params: list[Any] = []
        for col, val in (
            ("model_sha", model_sha),
            ("patch_sha", patch_sha),
            ("benchmark_id", benchmark_id),
            ("split", split),
            ("prompt_digest", prompt_digest),
            ("seed", seed),
            ("harness_version", harness_version),
        ):
            if val is not None:
                clauses.append(f"{col} = ?")
                params.append(val)
        sql = "DELETE FROM eval_cache"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        cur = self._conn.execute(sql, params)
        self._conn.commit()
        return cur.rowcount

    def count(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) FROM eval_cache").fetchone()
        return int(row[0]) if row else 0

    def stats(self) -> dict[str, int]:
        return {"entries": self.count(), "hits": self.hits, "misses": self.misses}


# ---------------------------------------------------------------------------
# 2. Lexical (13-gram) + Semantic (TF-IDF Cosine < 0.55) DecontaminationGuard
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DecontaminationVerdict:
    clean: bool
    lexical_hits: int
    matched_13grams: list[str]
    max_semantic_cosine: float
    closest_reference_id: str | None
    semantic_threshold: float
    ngram_size: int
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


def _ngrams(tokens: Sequence[str], n: int) -> set[tuple[str, ...]]:
    if len(tokens) < n:
        return set()
    return {tuple(tokens[i : i + n]) for i in range(len(tokens) - n + 1)}


class DecontaminationGuard:
    """Two-stage decontamination guard: exact 13-gram lexical + TF-IDF semantic cosine (< 0.55)."""

    def __init__(
        self,
        *,
        ngram_size: int = 13,
        semantic_threshold: float = 0.55,
    ) -> None:
        if ngram_size < 2:
            raise ValueError("ngram_size must be >= 2")
        if not (0.0 < semantic_threshold <= 1.0):
            raise ValueError("semantic_threshold must be in (0, 1]")
        self.ngram_size = ngram_size
        self.semantic_threshold = semantic_threshold
        self._ref_docs: list[tuple[str, list[str], Counter[str]]] = []
        self._ref_ngrams: dict[tuple[str, ...], str] = {}
        self._doc_freq: Counter[str] = Counter()

    def add_reference(self, ref_id: str, text: str) -> None:
        tokens = _tokenize(text)
        tf = Counter(tokens)
        self._ref_docs.append((ref_id, tokens, tf))
        for tok in tf:
            self._doc_freq[tok] += 1
        for ng in _ngrams(tokens, self.ngram_size):
            self._ref_ngrams.setdefault(ng, ref_id)

    def add_reference_corpus(self, items: Mapping[str, str] | Iterable[str]) -> None:
        if isinstance(items, Mapping):
            for ref_id, text in items.items():
                self.add_reference(str(ref_id), text)
        else:
            for idx, text in enumerate(items):
                self.add_reference(f"ref_{len(self._ref_docs) + idx}", text)

    def _tfidf_vector(self, tf: Counter[str], total_docs: int) -> dict[str, float]:
        vec: dict[str, float] = {}
        for tok, count in tf.items():
            if count <= 0:
                continue
            df = self._doc_freq.get(tok, 0)
            # Smooth IDF so corpus-only and query-only terms stay well-conditioned
            idf = math.log((1.0 + total_docs) / (1.0 + df)) + 1.0
            vec[tok] = (1.0 + math.log(count)) * idf
        return vec

    @staticmethod
    def _sparse_cosine(a: dict[str, float], b: dict[str, float]) -> float:
        if not a or not b:
            return 0.0
        if len(a) > len(b):
            a, b = b, a
        num = math.fsum(val * b.get(k, 0.0) for k, val in a.items())
        if num == 0.0:
            return 0.0
        na = math.sqrt(math.fsum(v * v for v in a.values()))
        nb = math.sqrt(math.fsum(v * v for v in b.values()))
        return num / (na * nb) if (na > 0.0 and nb > 0.0) else 0.0

    def check(self, text: str) -> DecontaminationVerdict:
        """Check a single candidate text against the indexed reference benchmark corpus."""
        tokens = _tokenize(text)
        cand_ngrams = _ngrams(tokens, self.ngram_size)
        matched = sorted(" ".join(ng) for ng in cand_ngrams if ng in self._ref_ngrams)

        max_cos = 0.0
        closest_id: str | None = None
        if self._ref_docs and tokens:
            total_docs = len(self._ref_docs) + 1
            cand_vec = self._tfidf_vector(Counter(tokens), total_docs)
            for ref_id, _, ref_tf in self._ref_docs:
                ref_vec = self._tfidf_vector(ref_tf, total_docs)
                cos = self._sparse_cosine(cand_vec, ref_vec)
                if cos > max_cos:
                    max_cos = cos
                    closest_id = ref_id

        lexical_contaminated = len(matched) > 0
        semantic_contaminated = max_cos >= self.semantic_threshold
        clean = not (lexical_contaminated or semantic_contaminated)

        reasons: list[str] = []
        if lexical_contaminated:
            reasons.append(f"lexical_{self.ngram_size}gram_overlap({len(matched)})")
        if semantic_contaminated:
            reasons.append(f"semantic_tfidf_cosine({max_cos:.4f}>={self.semantic_threshold})")
        reason = "clean" if clean else "; ".join(reasons)

        return DecontaminationVerdict(
            clean=clean,
            lexical_hits=len(matched),
            matched_13grams=matched[:20],
            max_semantic_cosine=max_cos,
            closest_reference_id=closest_id,
            semantic_threshold=self.semantic_threshold,
            ngram_size=self.ngram_size,
            reason=reason,
        )

    def check_batch(self, texts: Sequence[str]) -> DecontaminationVerdict:
        """Check a batch of texts; fails closed if any single text is contaminated."""
        worst_cos = 0.0
        worst_ref: str | None = None
        all_matched: list[str] = []
        for t in texts:
            v = self.check(t)
            all_matched.extend(v.matched_13grams)
            if v.max_semantic_cosine > worst_cos:
                worst_cos = v.max_semantic_cosine
                worst_ref = v.closest_reference_id
        dedup_matched = sorted(set(all_matched))
        clean = (len(dedup_matched) == 0) and (worst_cos < self.semantic_threshold)
        reason = "clean" if clean else (
            f"batch_contaminated(lexical={len(dedup_matched)}, max_cosine={worst_cos:.4f})"
        )
        return DecontaminationVerdict(
            clean=clean,
            lexical_hits=len(dedup_matched),
            matched_13grams=dedup_matched[:20],
            max_semantic_cosine=worst_cos,
            closest_reference_id=worst_ref,
            semantic_threshold=self.semantic_threshold,
            ngram_size=self.ngram_size,
            reason=reason,
        )


# ---------------------------------------------------------------------------
# 3. K=5 Watermark + P_reserved SUBMIT/WITHDRAW Gate
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GateDecision:
    action: Literal["CONTINUE", "SUBMIT", "WITHDRAW"]
    reason: str
    watermark_best: float
    non_improving_streak: int
    k_watermark: int
    p_reserved_score: float | None = None
    p_reserved_baseline: float | None = None
    p_reserved_delta: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class WatermarkSubmissionGate:
    """Enforces K=5 watermark patience and held-out ``P_reserved`` SUBMIT/WITHDRAW gating."""

    def __init__(
        self,
        baseline_dev_score: float,
        baseline_p_reserved_score: float,
        *,
        k_watermark: int = 5,
        min_dev_lift: float = 1e-4,
        min_p_reserved_lift: float = 0.0,
        max_guard_regression: float = 0.0,
    ) -> None:
        if k_watermark < 1:
            raise ValueError("k_watermark must be >= 1")
        self.baseline_dev_score = float(baseline_dev_score)
        self.baseline_p_reserved_score = float(baseline_p_reserved_score)
        self.k_watermark = k_watermark
        self.min_dev_lift = min_dev_lift
        self.min_p_reserved_lift = min_p_reserved_lift
        self.max_guard_regression = max_guard_regression

        self.best_dev_score = float(baseline_dev_score)
        self.non_improving_streak = 0
        self.accepted_steps = 0

    def observe_dev(self, dev_score: float, *, guard_delta: float = 0.0) -> tuple[bool, GateDecision]:
        """Observe one surgical step's dev score.

        Returns ``(keep_edit, decision)``. When ``non_improving_streak >= k_watermark``,
        if no net gain was achieved, signals ``WITHDRAW``; if positive gain was achieved,
        signals readiness for final ``P_reserved`` certification via ``evaluate_p_reserved``.
        """
        regressed_guard = guard_delta < -abs(self.max_guard_regression) - 1e-12
        improved = (not regressed_guard) and (dev_score > self.best_dev_score + self.min_dev_lift)

        if improved:
            self.best_dev_score = float(dev_score)
            self.non_improving_streak = 0
            self.accepted_steps += 1
            return (
                True,
                GateDecision(
                    action="CONTINUE",
                    reason=f"dev_improved({dev_score:.6f})",
                    watermark_best=self.best_dev_score,
                    non_improving_streak=self.non_improving_streak,
                    k_watermark=self.k_watermark,
                ),
            )

        self.non_improving_streak += 1
        if self.non_improving_streak >= self.k_watermark:
            if self.accepted_steps == 0:
                return (
                    False,
                    GateDecision(
                        action="WITHDRAW",
                        reason=f"watermark_exhausted(K={self.k_watermark}, no_improvement)",
                        watermark_best=self.best_dev_score,
                        non_improving_streak=self.non_improving_streak,
                        k_watermark=self.k_watermark,
                    ),
                )
            return (
                False,
                GateDecision(
                    action="CONTINUE",
                    reason=f"watermark_reached(K={self.k_watermark}); ready_for_p_reserved",
                    watermark_best=self.best_dev_score,
                    non_improving_streak=self.non_improving_streak,
                    k_watermark=self.k_watermark,
                ),
            )

        reason = "guard_regression" if regressed_guard else "no_dev_improvement"
        return (
            False,
            GateDecision(
                action="CONTINUE",
                reason=reason,
                watermark_best=self.best_dev_score,
                non_improving_streak=self.non_improving_streak,
                k_watermark=self.k_watermark,
            ),
        )

    def evaluate_p_reserved(
        self,
        p_reserved_score: float,
        *,
        decontamination_clean: bool = True,
        guard_delta: float = 0.0,
    ) -> GateDecision:
        """Final SUBMIT/WITHDRAW gate on held-out ``P_reserved`` split."""
        delta = float(p_reserved_score) - self.baseline_p_reserved_score
        if not decontamination_clean:
            return GateDecision(
                action="WITHDRAW",
                reason="decontamination_failed",
                watermark_best=self.best_dev_score,
                non_improving_streak=self.non_improving_streak,
                k_watermark=self.k_watermark,
                p_reserved_score=float(p_reserved_score),
                p_reserved_baseline=self.baseline_p_reserved_score,
                p_reserved_delta=delta,
            )
        if guard_delta < -abs(self.max_guard_regression) - 1e-12:
            return GateDecision(
                action="WITHDRAW",
                reason=f"guard_regression({guard_delta:.6f})",
                watermark_best=self.best_dev_score,
                non_improving_streak=self.non_improving_streak,
                k_watermark=self.k_watermark,
                p_reserved_score=float(p_reserved_score),
                p_reserved_baseline=self.baseline_p_reserved_score,
                p_reserved_delta=delta,
            )
        if delta > self.min_p_reserved_lift:
            return GateDecision(
                action="SUBMIT",
                reason=f"p_reserved_certified(+{delta:.6f})",
                watermark_best=self.best_dev_score,
                non_improving_streak=self.non_improving_streak,
                k_watermark=self.k_watermark,
                p_reserved_score=float(p_reserved_score),
                p_reserved_baseline=self.baseline_p_reserved_score,
                p_reserved_delta=delta,
            )
        return GateDecision(
            action="WITHDRAW",
            reason=f"p_reserved_insufficient_lift({delta:+.6f} <= {self.min_p_reserved_lift})",
            watermark_best=self.best_dev_score,
            non_improving_streak=self.non_improving_streak,
            k_watermark=self.k_watermark,
            p_reserved_score=float(p_reserved_score),
            p_reserved_baseline=self.baseline_p_reserved_score,
            p_reserved_delta=delta,
        )


# ---------------------------------------------------------------------------
# 4. Official Hanzo Science Client Helpers
# ---------------------------------------------------------------------------


HttpTransport = Callable[[str, str, dict[str, Any] | None, dict[str, str]], dict[str, Any]]


def _default_urllib_transport(
    method: str,
    url: str,
    body: dict[str, Any] | None,
    headers: dict[str, str],
    timeout: float = 60.0,
) -> dict[str, Any]:
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise ValueError(f"Unsupported URL scheme or host: {url!r}")
    data = json.dumps(body, separators=(",", ":"), allow_nan=False).encode("utf-8") if body is not None else None
    path = parts.path or "/"
    if parts.query:
        path = f"{path}?{parts.query}"
    conn_cls = HTTPSConnection if parts.scheme == "https" else HTTPConnection
    conn = conn_cls(parts.hostname, parts.port, timeout=timeout)
    try:
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", errors="replace")
        if resp.status >= 400:
            raise RuntimeError(f"Hanzo Science API {method} {url} failed ({resp.status}): {raw}")
        return json.loads(raw) if raw.strip() else {}
    finally:
        conn.close()


class HanzoScienceClient:
    """Lightweight stdlib client for Hanzo Science (`/v1/research` & `/v1/workflow`)."""

    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        org: str | None = None,
        project: str | None = None,
        timeout: float = 60.0,
        transport: HttpTransport | None = None,
    ) -> None:
        self.base_url = (base_url or os.environ.get("HANZO_API_BASE") or DEFAULT_API_BASE).rstrip("/")
        self.api_key = api_key if api_key is not None else os.environ.get("HANZO_API_KEY", "")
        self.org = org
        self.project = project
        self.timeout = timeout
        self._transport = transport

    def _headers(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        hdrs = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "hanzo-wsp/0.1.0",
        }
        if self.api_key:
            hdrs["Authorization"] = f"Bearer {self.api_key}"
        if self.org:
            hdrs["X-Org-Id"] = self.org
        if self.project:
            hdrs["X-Project-Id"] = self.project
        if extra:
            hdrs.update(extra)
        return hdrs

    def _post(
        self,
        path: str,
        payload: dict[str, Any],
        extra_headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        hdrs = self._headers(extra_headers)
        if self._transport is not None:
            return self._transport("POST", url, payload, hdrs)
        return _default_urllib_transport("POST", url, payload, hdrs, timeout=self.timeout)

    def register_expected_runs(
        self,
        study_id: str,
        expected_runs: Sequence[Mapping[str, Any]],
        *,
        project: str | None = None,
    ) -> dict[str, Any]:
        """Register expected runs for a study upfront for completeness auditing."""
        if not study_id:
            raise ValueError("study_id must be non-empty")
        payload: dict[str, Any] = {
            "study_id": study_id,
            "expected_runs": [dict(r) for r in expected_runs],
        }
        if project or self.project:
            payload["project"] = project or self.project
        return self._post(f"/v1/research/studies/{quote(study_id, safe='')}/expected-runs", payload)

    def dispatch_fleet_job(
        self,
        payload: Mapping[str, Any],
        *,
        namespace: str = "gpu-jobs",
        activity_type: str = "wsp.autopilot",
        target: str | None = None,
        idempotency_key: str | None = None,
        worker_budget_seconds: int | None = None,
    ) -> dict[str, Any]:
        """Dispatch a fleet job via ``/v1/workflow/namespaces/gpu-jobs/activities``."""
        body: dict[str, Any] = {
            "activity_type": activity_type,
            "input": dict(payload),
        }
        if target:
            body["task_queue"] = target
        if worker_budget_seconds is not None:
            body["worker_budget_seconds"] = int(worker_budget_seconds)
        extra: dict[str, str] = {}
        if idempotency_key:
            body["idempotency_key"] = idempotency_key
            extra["Idempotency-Key"] = idempotency_key
        return self._post(f"/v1/workflow/namespaces/{quote(namespace, safe='')}/activities", body, extra or None)

    def upload_artifact(
        self,
        kind: str,
        run_id: str,
        data: bytes,
        *,
        media_type: str = "application/octet-stream",
        artifact_id: str | None = None,
    ) -> dict[str, Any]:
        """Upload base64-encoded artifact bytes to ``/v1/research/artifacts``."""
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("data must be bytes")
        raw = bytes(data)
        sha = hashlib.sha256(raw).hexdigest()
        payload = {
            "kind": kind,
            "run_id": run_id,
            "artifact_id": artifact_id or f"{run_id}:{kind}",
            "sha256": sha,
            "content_sha256": sha,
            "content": base64.b64encode(raw).decode("ascii"),
            "media_type": media_type,
            "uncompressed_size": len(raw),
        }
        return self._post("/v1/research/artifacts", payload)

    def record_run(
        self,
        run: Mapping[str, Any],
        *,
        evidence_refs: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Record a run with ``evidence_refs`` at ``/v1/research/runs``."""
        rec = dict(run)
        if evidence_refs is not None:
            rec["evidence_refs"] = [str(ref) for ref in evidence_refs]
        elif "evidence_refs" not in rec:
            rec["evidence_refs"] = []
        return self._post("/v1/research/runs", {"runs": [rec]})


def register_expected_runs(
    study_id: str,
    expected_runs: Sequence[Mapping[str, Any]],
    *,
    project: str | None = None,
    client: HanzoScienceClient | None = None,
) -> dict[str, Any]:
    """Module-level helper calling ``HanzoScienceClient.register_expected_runs``."""
    return (client or HanzoScienceClient()).register_expected_runs(study_id, expected_runs, project=project)


def dispatch_fleet_job(
    payload: Mapping[str, Any],
    *,
    namespace: str = "gpu-jobs",
    activity_type: str = "wsp.autopilot",
    target: str | None = None,
    idempotency_key: str | None = None,
    worker_budget_seconds: int | None = None,
    client: HanzoScienceClient | None = None,
) -> dict[str, Any]:
    """Module-level helper dispatching to ``/v1/workflow/namespaces/gpu-jobs/activities``."""
    return (client or HanzoScienceClient()).dispatch_fleet_job(
        payload,
        namespace=namespace,
        activity_type=activity_type,
        target=target,
        idempotency_key=idempotency_key,
        worker_budget_seconds=worker_budget_seconds,
    )


def upload_artifact(
    kind: str,
    run_id: str,
    data: bytes,
    *,
    media_type: str = "application/octet-stream",
    artifact_id: str | None = None,
    client: HanzoScienceClient | None = None,
) -> dict[str, Any]:
    """Module-level helper uploading base64 artifact bytes to ``/v1/research/artifacts``."""
    return (client or HanzoScienceClient()).upload_artifact(
        kind, run_id, data, media_type=media_type, artifact_id=artifact_id
    )


def record_run(
    run: Mapping[str, Any],
    *,
    evidence_refs: Sequence[str] | None = None,
    client: HanzoScienceClient | None = None,
) -> dict[str, Any]:
    """Module-level helper recording a run with ``evidence_refs`` to ``/v1/research/runs``."""
    return (client or HanzoScienceClient()).record_run(run, evidence_refs=evidence_refs)


# ---------------------------------------------------------------------------
# 5. 6-Step Surgical 1-by-1 Autopilot State Machine
# ---------------------------------------------------------------------------


class AutopilotStep(str, Enum):
    """The 6 canonical surgical 1-by-1 autopilot steps."""

    DIAGNOSE = "1_diagnose"
    DECONTAMINATE = "2_decontaminate"
    SURGICAL_EDIT = "3_surgical_edit"
    EVALUATE_CACHED = "4_evaluate_cached"
    GATE_AND_ROLLBACK = "5_gate_and_rollback"
    RECORD_AND_PUBLISH = "6_record_and_publish"


@dataclass
class SurgicalCandidate:
    """One surgical 1-by-1 candidate hypothesis to test atomically."""

    candidate_id: str
    hypothesis: str
    probe_texts: list[str]
    edit_fn: Callable[[dict[str, Matrix]], dict[str, Matrix]]


@dataclass(frozen=True)
class StepRecord:
    candidate_id: str
    steps_executed: list[str]
    decontamination_clean: bool
    dev_score: float | None
    guard_delta: float
    cache_hit: bool
    kept: bool
    rolled_back: bool
    patch_sha256: str
    tx_id: str | None
    reason: str


@dataclass(frozen=True)
class AutopilotRunResult:
    schema_version: str
    model_sha: str
    benchmark_id: str
    final_decision: GateDecision
    final_weights: dict[str, Matrix]
    steps: list[StepRecord]
    accepted_count: int
    rollback_count: int
    cache_stats: dict[str, int]
    evidence_refs: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "model_sha": self.model_sha,
            "benchmark_id": self.benchmark_id,
            "final_decision": self.final_decision.to_dict(),
            "steps": [asdict(s) for s in self.steps],
            "accepted_count": self.accepted_count,
            "rollback_count": self.rollback_count,
            "cache_stats": self.cache_stats,
            "evidence_refs": self.evidence_refs,
        }


EvalFn = Callable[[dict[str, Matrix], str], tuple[float, float, dict[str, Any]]]


class SurgicalAutopilot:
    """6-step ``surgical-1by1-autopilot-v1`` orchestrator with atomic rollback and caching."""

    def __init__(
        self,
        *,
        model_sha: str,
        benchmark_id: str,
        prompt_digest: str,
        seed: int = 0,
        harness_version: str = AUTOPILOT_SCHEMA_VERSION,
        cache: EvalCache | None = None,
        decontamination_guard: DecontaminationGuard | None = None,
        rollback_store: AtomicRollbackStore | None = None,
        science_client: HanzoScienceClient | None = None,
        k_watermark: int = 5,
        min_dev_lift: float = 1e-4,
        min_p_reserved_lift: float = 0.0,
        max_guard_regression: float = 0.0,
    ) -> None:
        self.model_sha = model_sha
        self.benchmark_id = benchmark_id
        self.prompt_digest = prompt_digest
        self.seed = seed
        self.harness_version = harness_version
        self.cache = cache if cache is not None else EvalCache(":memory:")
        self.decontamination_guard = decontamination_guard if decontamination_guard is not None else DecontaminationGuard()
        self.rollback_store = rollback_store if rollback_store is not None else AtomicRollbackStore()
        self.science_client = science_client
        self.k_watermark = k_watermark
        self.min_dev_lift = min_dev_lift
        self.min_p_reserved_lift = min_p_reserved_lift
        self.max_guard_regression = max_guard_regression

    def _eval_cached(
        self,
        weights: dict[str, Matrix],
        patch_sha: str,
        split: str,
        eval_fn: EvalFn,
    ) -> tuple[float, float, dict[str, Any], bool]:
        key = EvalCacheKey(
            model_sha=self.model_sha,
            patch_sha=patch_sha,
            benchmark_id=self.benchmark_id,
            split=split,
            prompt_digest=self.prompt_digest,
            seed=self.seed,
            harness_version=self.harness_version,
        )
        cached = self.cache.get(key)
        if cached is not None:
            return cached.score, float(cached.metrics.get("guard_delta", 0.0)), cached.metrics, True
        score, guard_delta, extra = eval_fn(weights, split)
        metrics = dict(extra)
        metrics["guard_delta"] = float(guard_delta)
        self.cache.put(key, score, metrics)
        return float(score), float(guard_delta), metrics, False

    def run(
        self,
        initial_weights: Mapping[str, Sequence[Sequence[float]] | Any],
        candidates: Sequence[SurgicalCandidate],
        eval_fn: EvalFn,
        *,
        dev_split: str = "dev",
        reserved_split: str = "P_reserved",
        run_id: str | None = None,
    ) -> AutopilotRunResult:
        """Execute the 6-step surgical 1-by-1 loop over candidates and finalize on ``P_reserved``."""
        working: dict[str, Matrix] = {k: clone_matrix(to_matrix(v)) for k, v in initial_weights.items()}
        base_snapshot: dict[str, Matrix] = {k: clone_matrix(v) for k, v in working.items()}
        base_patch_sha = canonical_digest({k: matrix_digest(v) for k, v in sorted(working.items())})

        base_dev, _, _, _ = self._eval_cached(working, base_patch_sha, dev_split, eval_fn)
        base_res, _, _, _ = self._eval_cached(working, base_patch_sha, reserved_split, eval_fn)

        gate = WatermarkSubmissionGate(
            baseline_dev_score=base_dev,
            baseline_p_reserved_score=base_res,
            k_watermark=self.k_watermark,
            min_dev_lift=self.min_dev_lift,
            min_p_reserved_lift=self.min_p_reserved_lift,
            max_guard_regression=self.max_guard_regression,
        )

        step_records: list[StepRecord] = []
        accepted = 0
        rollbacks = 0
        all_clean = True
        early_withdraw: GateDecision | None = None

        for cand in candidates:
            executed: list[str] = []

            # Step 1: DIAGNOSE
            executed.append(AutopilotStep.DIAGNOSE.value)
            _oracle = weight_oracle_diagnostics(working)

            # Step 2: DECONTAMINATE
            executed.append(AutopilotStep.DECONTAMINATE.value)
            decon = self.decontamination_guard.check_batch(cand.probe_texts)
            if not decon.clean:
                all_clean = False
                step_records.append(
                    StepRecord(
                        candidate_id=cand.candidate_id,
                        steps_executed=executed,
                        decontamination_clean=False,
                        dev_score=None,
                        guard_delta=0.0,
                        cache_hit=False,
                        kept=False,
                        rolled_back=False,
                        patch_sha256="",
                        tx_id=None,
                        reason=f"rejected_decontamination:{decon.reason}",
                    )
                )
                continue

            # Step 3: SURGICAL_EDIT (inside atomic rollback transaction)
            executed.append(AutopilotStep.SURGICAL_EDIT.value)
            tx = self.rollback_store.begin_transaction(cand.candidate_id, working)
            proposed = cand.edit_fn({k: clone_matrix(v) for k, v in working.items()})
            proposed_mat = {k: to_matrix(v) for k, v in proposed.items()}
            patch_report: DeltaPatchReport = inspect_delta_patch(base_snapshot, proposed_mat)
            working.clear()
            working.update(proposed_mat)

            # Step 4: EVALUATE_CACHED
            executed.append(AutopilotStep.EVALUATE_CACHED.value)
            dev_score, guard_delta, _, cache_hit = self._eval_cached(
                working, patch_report.patch_sha256, dev_split, eval_fn
            )

            # Step 5: GATE_AND_ROLLBACK
            executed.append(AutopilotStep.GATE_AND_ROLLBACK.value)
            keep, decision = gate.observe_dev(dev_score, guard_delta=guard_delta)
            if keep:
                self.rollback_store.commit(tx.tx_id)
                accepted += 1
                rolled_back = False
            else:
                self.rollback_store.rollback(tx.tx_id, target_weights=working)
                rollbacks += 1
                rolled_back = True

            step_records.append(
                StepRecord(
                    candidate_id=cand.candidate_id,
                    steps_executed=executed,
                    decontamination_clean=True,
                    dev_score=dev_score,
                    guard_delta=guard_delta,
                    cache_hit=cache_hit,
                    kept=keep,
                    rolled_back=rolled_back,
                    patch_sha256=patch_report.patch_sha256,
                    tx_id=tx.tx_id,
                    reason=decision.reason,
                )
            )

            if decision.action == "WITHDRAW":
                early_withdraw = decision
                break
            if gate.non_improving_streak >= gate.k_watermark:
                break

        # Final held-out P_reserved gate
        final_patch_report = inspect_delta_patch(base_snapshot, working)
        if early_withdraw is not None:
            final_decision = early_withdraw
        else:
            p_res_score, p_res_guard, _, _ = self._eval_cached(
                working, final_patch_report.patch_sha256, reserved_split, eval_fn
            )
            final_decision = gate.evaluate_p_reserved(
                p_res_score,
                decontamination_clean=all_clean,
                guard_delta=p_res_guard,
            )

        # Step 6: RECORD_AND_PUBLISH
        evidence_refs: list[str] = []
        if self.science_client is not None:
            effective_run_id = run_id or f"wsp-{self.benchmark_id}-{final_patch_report.patch_sha256[:12]}"
            trace_bytes = json.dumps(
                {
                    "schema_version": AUTOPILOT_SCHEMA_VERSION,
                    "decision": final_decision.to_dict(),
                    "patch_sha256": final_patch_report.patch_sha256,
                    "steps": [asdict(s) for s in step_records],
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            art = self.science_client.upload_artifact(
                "autopilot_trace",
                effective_run_id,
                trace_bytes,
                media_type="application/json",
            )
            ref = str(art.get("sha256") or art.get("ref") or hashlib.sha256(trace_bytes).hexdigest())
            evidence_refs.append(f"artifact://{ref}")
            self.science_client.record_run(
                {
                    "id": effective_run_id,
                    "benchmark": self.benchmark_id,
                    "split": reserved_split,
                    "system": self.model_sha,
                    "version": final_patch_report.patch_sha256,
                    "notes": f"{AUTOPILOT_SCHEMA_VERSION} decision={final_decision.action}",
                },
                evidence_refs=evidence_refs,
            )

        return AutopilotRunResult(
            schema_version=AUTOPILOT_SCHEMA_VERSION,
            model_sha=self.model_sha,
            benchmark_id=self.benchmark_id,
            final_decision=final_decision,
            final_weights=working,
            steps=step_records,
            accepted_count=accepted,
            rollback_count=rollbacks,
            cache_stats=self.cache.stats(),
            evidence_refs=evidence_refs,
        )
