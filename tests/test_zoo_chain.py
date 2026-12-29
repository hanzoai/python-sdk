"""Zoo's public chain contract, using Cloud's captured Hanzo block 3 credit."""

from __future__ import annotations

import json
from typing import Any, get_type_hints
from unittest import TestCase

from hanzoai.zoo import ChainOut, PoAIAnchor
from hanzoai.zoo_chain import _wei

# apps/science/zoo/chain_test.go, creditedLogs. The fixed reader clock below
# exercises the response shape without claiming that this observation is current.
_CREDIT: PoAIAnchor = {
    "claim": "0x166f485bc1cade4b2e0f5ce4f5a1d672e0688fc79b99888eaa656120eb11f0ea",
    "chain_id": 36963,
    "block": 3,
    "tx": "0x7d2cf5d9ce833dd6876f14bdc0a4019ea08f6ce9d72a604051aefaa845bedaf7",
    "user": "0xf20a4a55c634f793cb69173768dd948b15a65915",
    "provider": "0xf20a4a55c634f793cb69173768dd948b15a65915",
    "user_wei": "700000000000000000",
    "provider_wei": "300000000000000000",
    "settled_at": "2026-12-28T01:13:30Z",
}


def _window() -> dict[str, Any]:
    return {
        "status": "live",
        "cached": False,
        "fetched_at": _CREDIT["settled_at"],
        "hanzo_mainnet": {"key": "hanzo/mainnet", "chain_id": 36963, "network_id": 1, "height": 3, "has_quorum": True},
        "zoo_mainnet": {"key": "zoo/mainnet", "chain_id": 200200, "network_id": 1, "height": 512, "has_quorum": True},
        "poai_anchors": [dict(_CREDIT)],
    }


class TestChain(TestCase):
    def test_public_credit_round_trip(self) -> None:
        data = _window()
        result = ChainOut.read(data)
        self.assertEqual(result.poai_anchors_status, "live")
        self.assertEqual(result.poai_anchors, (_CREDIT,))
        self.assertEqual(result.raw, data)
        self.assertEqual(get_type_hints(ChainOut)["poai_anchors"], tuple[PoAIAnchor, ...])
        self.assertEqual(PoAIAnchor.__optional_keys__, {"settled_at"})
        self.assertEqual(json.loads(json.dumps(result.poai_anchors)), [_CREDIT])
        self.assertIsInstance(result.poai_anchors[0]["user_wei"], str)
        data["poai_anchors"][0].pop("settled_at")
        self.assertNotIn("settled_at", ChainOut.read(data).poai_anchors[0])

    def test_cache_empty_and_outage(self) -> None:
        data = _window()
        self.assertEqual(ChainOut.read({**data, "cached": True}).poai_anchors_status, "cached")
        stale = ChainOut.read({**data, "status": "degraded", "cached": True})
        self.assertEqual(stale.poai_anchors_status, "stale")
        self.assertEqual(stale.poai_anchors, (_CREDIT,))
        data["poai_anchors"] = []
        self.assertEqual(ChainOut.read(data).poai_anchors_status, "live")
        for section, key, invalid in (
            ("quasar", "quorum_term", 2**64),
            ("qchain", "epoch", -1),
            ("qchain", "height", False),
            ("zoo_mainnet", "network_id", 2**32),
        ):
            with self.subTest(section=section, key=key), self.assertRaises(ValueError):
                ChainOut.read({**data, section: {key: invalid}})
        self.assertEqual(ChainOut.read({**data, "status": "degraded"}).poai_anchors_status, "unavailable")
        self.assertEqual(ChainOut.read({**data, "poai_anchors": None}).poai_anchors_status, "unavailable")
        data.pop("poai_anchors")
        self.assertEqual(ChainOut.read(data).poai_anchors_status, "unavailable")
        self.assertEqual(ChainOut.read({"status": "degraded", "poai_anchors": []}).poai_anchors_status, "unavailable")

    def test_limits_preserve_integer_precision(self) -> None:
        for value in ("0", str(2**256 - 1)):
            self.assertEqual(_wei(value), value)
        for bad in (False, 0, 1.0, "01", "-1", "+1", " 1", "1\n", "1e9", "1.0", "", "９", str(2**256)):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                _wei(bad)
        data = _window()
        data["hanzo_mainnet"].update(height=2**64 - 1, has_quorum=False)
        data["poai_anchors"] = []
        self.assertEqual(ChainOut.read(data).poai_anchors_status, "live")

    def test_refuse_bad_credits_without_echoing_values(self) -> None:
        for field, bad in (
            ("chain_id", 200200),
            ("chain_id", 36963.0),
            ("claim", ""),
            ("tx", "0x01"),
            ("provider", "0x"),
            ("user", None),
            ("user_wei", 1),
            ("provider_wei", "private-value"),
            ("block", True),
            ("block", 3.0),
            ("block", -1),
            ("block", 2**64),
            ("block", 4),
            ("settled_at", "2026-02-29T00:00:00Z"),
        ):
            data = _window()
            data["poai_anchors"][0][field] = bad
            with self.subTest(field=field), self.assertRaises(ValueError) as e:
                ChainOut.read(data)
            self.assertNotIn("private-value", str(e.exception))
        data = _window()
        for rows in (
            [_CREDIT, {**_CREDIT, "claim": "0x" + _CREDIT["claim"][2:].upper()}],
            [_CREDIT] * 257,
            "bad",
            [{}],
        ):
            with self.assertRaises(ValueError):
                ChainOut.read({**data, "poai_anchors": rows})

    def test_require_matching_observation(self) -> None:
        for patch in (
            {"height": 259},
            {"height": 2**64},
            {"height": -1},
            {"height": 3.0},
            {"key": "hanzo/testnet"},
            {"chain_id": 200200},
            {"network_id": True},
            {"has_quorum": "true"},
        ):
            data = _window()
            data["hanzo_mainnet"].update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                ChainOut.read(data)
        data = _window()
        for bad in ({"status": "degraded"}, {"cached": "false"}, {"zoo_mainnet": None}, {"fetched_at": ""}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ChainOut.read({**data, **bad})

    def test_public_projection_including_raw(self) -> None:
        data = _window()
        data["internal"] = data["detail"] = "private-value"
        data["poai_anchors"][0].update(study="private-value", anchor_status="private-value")
        data["hanzo_mainnet"]["owner_id"] = "private-value"
        data["quasar"] = {
            "kv": {"service": "kv", "epoch": 177, "owner_id": "private-value"},
            "sql": {"service": "kv", "owner_id": "private-value"},
        }
        data["governance"] = {"zoo_dao": {"chain_id": 200200, "internal": "private-value"}}
        result = ChainOut.read(data)
        self.assertEqual(result.poai_anchors, (_CREDIT,))
        self.assertEqual(result.quasar, {"kv": {"service": "kv", "epoch": 177, "owner_id": ""}})
        self.assertEqual(result.governance, {"zoo_dao": {"chain_id": 200200}})
        self.assertNotIn("private-value", repr(result))
        self.assertNotIn("private-value", json.dumps(result.raw))
        self.assertEqual(data["quasar"]["kv"]["owner_id"], "private-value")
