"""Public Zoo chain observations and the Hanzo Credited log window."""

import re
from typing import Any, Self, Literal, Mapping, Iterable, TypedDict, NotRequired
from datetime import datetime
from dataclasses import field, dataclass

from hanzoai.zoo_index import ChainNetworkState
from hanzoai.zoo_records import ZooVoteURLs, GovernanceLinks, ZooGovernanceContract

_HANZO = 36963
_ZOO = 200200
_WINDOW = 256
_MAX_WEI = str((1 << 256) - 1)
_DEGRADED = "chain state upstream temporarily unavailable"
_UNSIGNED = {"network_id": 32, "height": 64, "epoch": 64, "quorum_term": 64}
_WindowStatus = Literal["live", "cached", "stale", "unavailable"]


class PoAIAnchor(TypedDict):
    """Inclusion of a credit event. Verify finality separately using tx."""

    claim: str
    chain_id: int
    block: int
    tx: str
    user: str
    provider: str
    user_wei: str
    provider_wei: str
    settled_at: NotRequired[str]


def _hex(value: Any, digits: int) -> str:
    if not isinstance(value, str) or re.fullmatch(rf"0x[0-9a-fA-F]{{{digits}}}", value) is None:
        raise ValueError("Invalid Zoo credit hash or address")
    return value


def _wei(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"0|[1-9][0-9]{0,77}", value):
        raise ValueError("Expected an unsigned decimal wei string")
    if len(value) == len(_MAX_WEI) and value > _MAX_WEI:
        raise ValueError("Wei amount exceeds uint256")
    return value


def _timestamp(value: Any) -> bool:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value):
        return False
    try:
        return datetime.fromisoformat(value).year >= 1970
    except ValueError:
        return False


def _anchors(rows: list[Any], height: int) -> tuple[PoAIAnchor, ...]:
    if len(rows) > _WINDOW:
        raise ValueError("Zoo credit window exceeds the server limit")
    seen: set[str] = set()
    result: list[PoAIAnchor] = []
    for row in rows:
        if not isinstance(row, Mapping) or type(row.get("chain_id")) is not int or row.get("chain_id") != _HANZO:
            raise ValueError("Expected a Hanzo mainnet credit")
        block = row.get("block")
        if type(block) is not int or not max(0, height - _WINDOW + 1) <= block <= height:
            raise ValueError("Credit outside the observed block window")
        claim = _hex(row.get("claim"), 64)
        if claim.lower() in seen:
            raise ValueError("Duplicate Zoo credit claim")
        seen.add(claim.lower())
        anchor: PoAIAnchor = {
            "claim": claim,
            "chain_id": _HANZO,
            "block": block,
            "tx": _hex(row.get("tx"), 64),
            "user": _hex(row.get("user"), 40),
            "provider": _hex(row.get("provider"), 40),
            "user_wei": _wei(row.get("user_wei")),
            "provider_wei": _wei(row.get("provider_wei")),
        }
        if "settled_at" in row:
            if not _timestamp(row["settled_at"]):
                raise ValueError("Invalid credit block timestamp")
            anchor["settled_at"] = row["settled_at"]
        result.append(anchor)
    return tuple(result)


def _fields(body: Any, keys: Iterable[str]) -> dict[str, Any]:
    """Keep only public scalar fields, including in the raw response view."""
    if not isinstance(body, Mapping):
        return {}
    out: dict[str, Any] = {}
    for key in keys:
        if key not in body:
            continue
        value = body[key]
        bits = _UNSIGNED.get(key)
        if bits and (type(value) is not int or not 0 <= value < 1 << bits):
            raise ValueError("Invalid unsigned Zoo chain counter")
        if type(value) in (str, int, bool):
            out[key] = value
    return out


def _mainnet(source: Any, brand: str, chain_id: int) -> tuple[dict[str, Any] | None, int | None]:
    if not isinstance(source, Mapping):
        return None, None
    data = _fields(source, ChainNetworkState.model_fields.keys() - {"aliases"})
    aliases = source.get("aliases")
    if isinstance(aliases, list) and all(isinstance(a, str) for a in aliases):
        data["aliases"] = list(aliases)
    height = data.get("height")
    complete = (
        data.get("chain_id") == chain_id
        and data.get("network_id") in (1, chain_id)
        and str(data.get("key", "")).lower() == brand + "/mainnet"
        and str(data.get("brand", "")).lower() in ("", brand)
        and str(data.get("network", "")).lower() in ("", "mainnet")
        and isinstance(source.get("has_quorum"), bool)
    )
    return data, height if complete else None


def _quasar(source: Any) -> dict[str, Any] | None:
    if not isinstance(source, Mapping):
        return None
    data = _fields(
        source,
        (
            "height",
            "head_hash",
            "state_root",
            "public_state_hash",
            "quorum_term",
            "has_quorum",
            "committee_members_alive",
            "quorum_threshold",
        ),
    )
    for name in ("kv", "sql"):
        lease = _fields(source.get(name), ("service", "epoch"))
        if lease.get("service") == name:
            data[name] = {**lease, "owner_id": ""}
    return data


def _governance(source: Any) -> dict[str, Any]:
    if not isinstance(source, Mapping):
        return {}
    nested = ("zoo_dao", "hanzo_governor", "lux_dao", "vote_urls")
    data = _fields(source, GovernanceLinks.model_fields.keys() - {*nested, "key_zips"})
    zips = source.get("key_zips")
    if isinstance(zips, list) and all(isinstance(z, str) for z in zips):
        data["key_zips"] = list(zips)
    for key in nested:
        if isinstance(source.get(key), Mapping):
            schema = ZooVoteURLs if key == "vote_urls" else ZooGovernanceContract
            data[key] = _fields(source[key], schema.model_fields)
    return data


@dataclass(frozen=True)
class ChainOut:
    """Zoo chain state. Only live and cached windows can report a current empty observation."""

    status: str = ""
    cached: bool = False
    fetched_at: str = ""
    detail: str = ""
    zoo_mainnet: dict[str, Any] | None = None
    hanzo_mainnet: dict[str, Any] | None = None
    qchain: dict[str, Any] | None = None
    quasar: dict[str, Any] | None = None
    poai_anchors: tuple[PoAIAnchor, ...] = ()
    governance: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)
    poai_anchors_status: _WindowStatus = field(default="unavailable", kw_only=True)

    @classmethod
    def read(cls, body: Any) -> Self:
        """Decode the public projection without inferring settlement or quorum."""
        if not isinstance(body, Mapping):
            raise ValueError("Expected a Zoo chain response")
        status = body.get("status", "")
        if status not in ("live", "degraded", "unavailable", ""):
            raise ValueError("Unexpected Zoo chain status")
        cached = body.get("cached", False)
        if not isinstance(cached, bool):
            raise ValueError("Invalid Zoo chain cache flag")
        fetched_at = body.get("fetched_at", "")
        if fetched_at and not _timestamp(fetched_at):
            raise ValueError("Invalid Zoo observation timestamp")
        zoo, zoo_height = _mainnet(body.get("zoo_mainnet"), "zoo", _ZOO)
        hanzo, height = _mainnet(body.get("hanzo_mainnet"), "hanzo", _HANZO)
        anchors: tuple[PoAIAnchor, ...] = ()
        state: _WindowStatus = "unavailable"
        rows = body.get("poai_anchors")
        if rows is not None and not isinstance(rows, list):
            raise ValueError("Expected a Zoo credit list")
        if rows is not None and height is not None and zoo_height is not None and fetched_at and "cached" in body:
            if status == "live":
                state = "cached" if cached else "live"
            elif status == "degraded" and cached:
                state = "stale"
            anchors = _anchors(rows, height)
        if rows and state == "unavailable":
            raise ValueError("Missing observation for Zoo credits")

        raw: dict[str, Any] = {"status": status, "cached": cached}
        if fetched_at:
            raw["fetched_at"] = fetched_at
        if body.get("detail") == _DEGRADED:
            raw["detail"] = _DEGRADED
        if zoo is not None:
            raw["zoo_mainnet"] = zoo
        if hanzo is not None:
            raw["hanzo_mainnet"] = hanzo
        if isinstance(body.get("qchain"), Mapping):
            raw["qchain"] = _fields(body["qchain"], ("height", "tip_hash", "epoch", "epoch_commitment_root"))
        if (quasar := _quasar(body.get("quasar"))) is not None:
            raw["quasar"] = quasar
        if rows is not None:
            raw["poai_anchors"] = list(anchors)
        if "governance" in body:
            raw["governance"] = _governance(body["governance"])
        return cls(**{**raw, "poai_anchors": anchors}, raw=raw, poai_anchors_status=state)
