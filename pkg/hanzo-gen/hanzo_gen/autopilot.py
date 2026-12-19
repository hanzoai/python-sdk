"""surgical-1by1-autopilot-v1 kernels: the 7-tuple cache key, the config gate, the watermark, decontamination.

Mirrors ``src/autopilot/{cache,engine,decontam}.rs``; ``spec/fixtures/autopilot.json`` is the contract.
"""

from __future__ import annotations

import math
import struct
import hashlib
from typing import Any, Mapping, Sequence
from dataclasses import dataclass

PROTOCOL = "surgical-1by1-autopilot-v1"
DEFAULT_NGRAM_SIZE = 13
DEFAULT_MAX_TFIDF_COSINE = 0.55


@dataclass(frozen=True)
class CacheKey:
    """Mutating any of the seven fields yields a distinct digest and forces a cache miss."""

    checkpoint_sha256: str
    engine_commit: str
    runtime_config_sha256: str
    harness_sha256: str
    prompt_digest: str
    seed: int
    item_id: str

    def digest(self) -> str:
        h = bytearray()
        for f in (self.checkpoint_sha256, self.engine_commit, self.runtime_config_sha256, self.harness_sha256, self.prompt_digest, self.item_id):
            raw = f.encode("utf-8")
            h += struct.pack("<Q", len(raw)) + raw
        h += struct.pack("<Q", self.seed)
        return hashlib.sha256(bytes(h)).hexdigest()


def validate_config(max_tensors: int, max_rel_frob: float, max_calign_leak: float, lora_forbidden: bool, watermark_interval_k: int) -> None:
    """The surgical budget: at most two tensors, 0.35% relative Frobenius, 1e-6 alignment leak, no LoRA."""
    if max_tensors == 0 or max_tensors > 2:
        raise ValueError(f"surgical-1by1-autopilot-v1 requires max_tensors in 1..=2, got {max_tensors}")
    if max_rel_frob <= 0.0 or max_rel_frob > 0.0035 + 1e-12:
        raise ValueError(f"surgical-1by1-autopilot-v1 requires max_rel_frob <= 0.0035 (0.35%), got {max_rel_frob}")
    if max_calign_leak <= 0.0 or max_calign_leak > 1e-6 + 1e-15:
        raise ValueError(f"surgical-1by1-autopilot-v1 requires max_calign_leak <= 1e-6, got {max_calign_leak:.3e}")
    if not lora_forbidden:
        raise ValueError("surgical-1by1-autopilot-v1 mandates lora_forbidden=true")
    if watermark_interval_k == 0:
        raise ValueError("watermark_interval_k must be >= 1")


def watermark_regressed(previous: float, observed: float) -> bool:
    """The full-split score fell below the last watermark by more than rounding."""
    return observed + 1e-12 < previous


def _tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    cur: list[str] = []
    for ch in text:
        if ch.isalnum():
            cur.append(ch.lower())
        elif cur:
            tokens.append("".join(cur))
            cur = []
    if cur:
        tokens.append("".join(cur))
    return tokens


def _word_ngrams(tokens: Sequence[str], n: int) -> set[str]:
    if n == 0 or len(tokens) < n:
        return set()
    return {" ".join(tokens[i : i + n]) for i in range(len(tokens) - n + 1)}


def _char_ngrams(text: str, n: int) -> set[str]:
    chars = [c for ch in text if not ch.isspace() for c in ch.lower()]
    if n == 0 or len(chars) < n:
        return set()
    return {"".join(chars[i : i + n]) for i in range(len(chars) - n + 1)}


def _tfidf(docs: Sequence[Sequence[str]]) -> list[dict[int, float]]:
    vocab: dict[str, int] = {}
    df: list[int] = []
    per_doc: list[dict[int, int]] = []
    for toks in docs:
        counts: dict[int, int] = {}
        for tok in toks:
            if tok not in vocab:
                vocab[tok] = len(vocab)
                df.append(0)
            i = vocab[tok]
            counts[i] = counts.get(i, 0) + 1
        for i in counts:
            df[i] += 1
        per_doc.append(counts)
    num_docs = float(max(len(docs), 1))
    out: list[dict[int, float]] = []
    for counts in per_doc:
        total = float(max(sum(counts.values()), 1))
        vec: dict[int, float] = {}
        norm_sq = 0.0
        for i in sorted(counts):
            w = (counts[i] / total) * (math.log((num_docs + 1.0) / (df[i] + 1.0)) + 1.0)
            norm_sq += w * w
            vec[i] = w
        norm = max(math.sqrt(norm_sq), 1e-12)
        out.append({i: w / norm for i, w in vec.items()})
    return out


def _cosine(a: Mapping[int, float], b: Mapping[int, float]) -> float:
    small, large = (a, b) if len(a) <= len(b) else (b, a)
    total = 0.0
    for k in sorted(small):
        if k in large:
            total += small[k] * large[k]
    return min(max(total, 0.0), 1.0)


def verify_decontamination(dev: Sequence[Mapping[str, str]], reserved: Sequence[Mapping[str, str]], ngram_size: int = DEFAULT_NGRAM_SIZE, max_cosine: float = DEFAULT_MAX_TFIDF_COSINE) -> dict[str, Any]:
    """Lexical n-gram (13) plus TF-IDF cosine (< 0.55) decontamination of ``T_dev`` against ``P_reserved``."""
    n = ngram_size or DEFAULT_NGRAM_SIZE
    dev_ids = {d["id"] for d in dev}
    duplicates = sorted({r["id"] for r in reserved if r["id"] in dev_ids})
    tokens = [_tokenize(d["text"]) for d in [*dev, *reserved]]
    vecs = _tfidf(tokens)
    nd = len(dev)
    words = [_word_ngrams(t, n) for t in tokens]
    chars = [_char_ngrams(d["text"], n) if len(tokens[i]) < n else None for i, d in enumerate([*dev, *reserved])]

    hits: list[dict[str, Any]] = []
    lexical = semantic = 0
    max_observed = 0.0
    for i, d in enumerate(dev):
        for j, r in enumerate(reserved):
            lex = len(words[i] & words[nd + j])
            if lex == 0 and chars[i] is not None and chars[nd + j] is not None:
                common = len(chars[i] & chars[nd + j])
                if common > 0 and common >= min(len(chars[i]), len(chars[nd + j])):
                    lex = common
            cos = _cosine(vecs[i], vecs[nd + j])
            max_observed = max(max_observed, cos)
            is_lex, is_sem = lex > 0, cos >= max_cosine
            if is_lex or is_sem:
                lexical += is_lex
                semantic += is_sem
                kind = "lexical_13gram+semantic_tfidf" if is_lex and is_sem else "lexical_13gram" if is_lex else "semantic_tfidf"
                hits.append({"dev_id": d["id"], "reserved_id": r["id"], "kind": kind, "lexical_13gram_matches": lex, "tfidf_cosine": cos})
    return {
        "clean": not duplicates and not hits,
        "dev_count": nd,
        "reserved_count": len(reserved),
        "ngram_size": n,
        "max_tfidf_cosine_threshold": max_cosine,
        "max_observed_cosine": max_observed,
        "duplicate_ids": duplicates,
        "lexical_hits": lexical,
        "semantic_hits": semantic,
        "hits": hits,
    }
