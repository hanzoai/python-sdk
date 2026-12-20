"""The A-Chain's receipts as a verifier reads them; mirrors ``src/receipt/chain.rs``.

``AInferenceReceipt`` of lux chains/aivm (``receipts.go``): a 355-byte pinned encoding, hashed as
``keccak(DomainReceipt || encoding)``, proven under ``receipt_root`` by the chain's keccak Merkle
tree (``quorum_merkle.go``). How a node reads the chain is the small interface of ``ChainSnapshot``;
the wiring that serves live receipts is on another branch, so nothing here has read a live chain.
"""

from __future__ import annotations

from typing import Any

from .ledger import FOUND, LOCAL, MISSING, UNREACHABLE, Origin, ix

DOMAIN_RECEIPT = b"lux/aivmbridge/receipt/v1"
MAX_PROOF_DEPTH = 32
COMPLETED = 2
FAILED = 3

_MASK = (1 << 64) - 1
_RC = (
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000, 0x000000000000808B, 0x0000000080000001,
    0x8000000080008081, 0x8000000000008009, 0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003, 0x8000000000008002, 0x8000000000000080,
    0x000000000000800A, 0x800000008000000A, 0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
)
_ROT = ((0, 36, 3, 41, 18), (1, 44, 10, 45, 2), (62, 6, 43, 15, 61), (28, 55, 25, 21, 56), (27, 20, 39, 8, 14))


def _rol(v: int, n: int) -> int:
    n %= 64
    return ((v << n) | (v >> (64 - n))) & _MASK if n else v


def _permute(a: list[int]) -> list[int]:
    for rc in _RC:
        c = [a[x] ^ a[x + 5] ^ a[x + 10] ^ a[x + 15] ^ a[x + 20] for x in range(5)]
        d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
        a = [a[i] ^ d[i % 5] for i in range(25)]
        b = [0] * 25
        for x in range(5):
            for y in range(5):
                b[y + 5 * ((2 * x + 3 * y) % 5)] = _rol(a[x + 5 * y], _ROT[x][y])
        a = [b[x + 5 * y] ^ (~b[(x + 1) % 5 + 5 * y] & b[(x + 2) % 5 + 5 * y] & _MASK) for y in range(5) for x in range(5)]
        a[0] ^= rc
    return a


def keccak256(*parts: bytes) -> bytes:
    """Keccak-256 (the original padding, not SHA3-256)."""
    data = bytearray(b"".join(parts))
    data.append(0x01)
    data.extend(b"\x00" * (-len(data) % 136))
    data[-1] |= 0x80
    a = [0] * 25
    for off in range(0, len(data), 136):
        block = data[off:off + 136]
        for i in range(17):
            a[i] ^= int.from_bytes(block[8 * i:8 * i + 8], "little")
        a = _permute(a)
    return b"".join(a[i].to_bytes(8, "little") for i in range(4))


def _bytes(v: Any, n: int) -> bytes | None:
    if not isinstance(v, str):
        return None
    s = v[2:] if v.startswith("0x") else v
    if len(s) != 2 * n or any(ch not in "0123456789abcdefABCDEF" for ch in s):
        return None
    return bytes.fromhex(s)


def _word(v: Any) -> bytes | None:
    """A ``uint256`` as the chain's JSON writes it: decimal digits, or ``0x`` and hex digits, nothing else."""
    if not isinstance(v, str):
        return None
    if v.startswith("0x"):
        digits, base, alphabet = v[2:], 16, "0123456789abcdefABCDEF"
    else:
        digits, base, alphabet = v, 10, "0123456789"
    if not digits or any(ch not in alphabet for ch in digits):
        return None
    digits = digits.lstrip("0") or "0"
    if len(digits) > 40:
        return None
    n = int(digits, base)
    return n.to_bytes(32, "big") if n < 1 << 128 else None


def _int(v: Any, size: int) -> bytes | None:
    return v.to_bytes(size, "big") if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 1 << (8 * size) else None


def encode(r: dict[str, Any]) -> bytes | None:
    """The pinned 355-byte encoding of an ``AInferenceReceipt``."""
    parts = [_int(r.get("version"), 2)]
    parts += [_bytes(r.get(k), 32) for k in ("intentId", "taskId", "cChainId", "aChainId")]
    parts.append(_bytes(r.get("requester"), 20))
    parts += [_bytes(r.get(k), 32) for k in ("modelSpecHash", "promptHash", "canonicalOutputHash")]
    parts += [_int(r.get("status"), 1), _int(r.get("n"), 2), _int(r.get("threshold"), 2)]
    parts += [_bytes(r.get(k), 32) for k in ("winnersRoot", "operatorsRoot")]
    parts += [_word(r.get("feePaid")), _int(r.get("settledAtHeight"), 8)]
    return None if any(p is None for p in parts) else b"".join(parts)  # type: ignore[arg-type]


def receipt_hash(r: dict[str, Any]) -> bytes | None:
    e = encode(r)
    return None if e is None else keccak256(DOMAIN_RECEIPT, e)


def proof_holds(leaf: bytes, proof: Any, root: bytes) -> bool:
    """``VerifyReceiptProof``: the leaf-hashed receipt folded with its siblings is ``root`` and the index is spent."""
    if not isinstance(proof, dict) or not isinstance(proof.get("siblings"), list) or type(proof.get("index")) is not int:
        return False
    idx, sibs = proof["index"], proof["siblings"]
    if len(sibs) > MAX_PROOF_DEPTH or not 0 <= idx < 1 << 32:
        return False
    cur = keccak256(leaf)
    for s in sibs:
        sib = _bytes(s, 32)
        if sib is None:
            return False
        cur = keccak256(cur, sib) if idx % 2 == 0 else keccak256(sib, cur)
        idx //= 2
    return idx == 0 and cur == root


_ABSENT = object()


class ChainSnapshot:
    """The chain as a file: ``{receipts: {<promptHash>: [{receipt, proof, root}]}, requesters: {<address>: [{receipt, proof,
    root}]}, weights: {<modelSpecHash>:
    <weightHash>}, roots: [<receipt_root>], attested: {<height>: bool}, times: {<height>: <RFC 3339>}}``.
    A section absent is unreachable."""

    def __init__(self, data: Any, origin: Origin = LOCAL) -> None:
        self.d, self.origin = data, origin

    def _section(self, name: str) -> Any:
        return ix(self.d, name)

    @staticmethod
    def _by(section: Any, h: bytes) -> Any:
        """The entry of a section keyed by a hash, tolerating the chain's ``0x`` prefix; ``_ABSENT`` for none (a JSON
        null entry is an entry)."""
        if not isinstance(section, dict):
            return _ABSENT
        return section[h.hex()] if h.hex() in section else section.get("0x" + h.hex(), _ABSENT)

    @staticmethod
    def _exported(rows: list[Any]) -> tuple[str, Any]:
        out = []
        for r in rows:
            root = _bytes(ix(r, "root"), 32)
            if root is None:
                return UNREACHABLE, None
            out.append({"receipt": ix(r, "receipt"), "proof": ix(r, "proof"), "root": root})
        return FOUND, out

    def receipts(self, prompt: bytes) -> tuple[str, Any]:
        sec = self._section("receipts")
        if sec is None:
            return UNREACHABLE, None
        rows = self._by(sec, prompt)
        return self._exported(rows) if isinstance(rows, list) else (MISSING, None)

    def by_requester(self, requester: bytes) -> tuple[str, Any]:
        """Every settled receipt an account requested, in settlement order: the attempts it made, whichever prompt they carried."""
        sec = self._section("requesters")
        if sec is None:
            return UNREACHABLE, None
        rows = sec[requester.hex()] if isinstance(sec, dict) and requester.hex() in sec else (sec.get("0x" + requester.hex()) if isinstance(sec, dict) else None)
        return self._exported(rows) if isinstance(rows, list) else (MISSING, None)

    def weight_hash(self, model: bytes) -> tuple[str, Any]:
        sec = self._section("weights")
        if sec is None:
            return UNREACHABLE, None
        w = self._by(sec, model)
        if w is _ABSENT:
            return MISSING, None
        w = _bytes(w, 32)
        return (FOUND, w) if w is not None else (UNREACHABLE, None)

    def root_committed(self, root: bytes) -> tuple[str, Any]:
        sec = self._section("roots")
        if not isinstance(sec, list):
            return UNREACHABLE, None
        return FOUND, any(_bytes(r, 32) == root for r in sec)

    def attested_at(self, height: int) -> tuple[str, Any]:
        sec = self._section("attested")
        if sec is None:
            return UNREACHABLE, None
        v = sec.get(str(height)) if isinstance(sec, dict) else None
        return (FOUND, v) if isinstance(v, bool) else (MISSING, None)

    def block_time(self, height: int) -> tuple[str, Any]:
        sec = self._section("times")
        if sec is None:
            return UNREACHABLE, None
        v = sec.get(str(height)) if isinstance(sec, dict) else None
        return (FOUND, v) if isinstance(v, str) else (MISSING, None)
