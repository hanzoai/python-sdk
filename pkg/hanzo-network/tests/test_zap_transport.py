"""Unit and round-trip tests for the native ZAP peer-to-peer transport."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from hanzo_network import create_agent, create_distributed_network
from hanzo_network.distributed.zap import (
    ZAP_MAGIC,
    ZapPeerHandle,
    ZapServer,
    decode_frame,
    decode_message,
    encode_frame,
    encode_message,
)
from hanzo_network.inference.shard import Shard
from hanzo_network.topology.device_capabilities import (
    UNKNOWN_DEVICE_CAPABILITIES,
    DeviceCapabilities,
    DeviceFlops,
)
from hanzo_network.topology.topology import Topology

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]


class _EventHook:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def trigger_all(self, *args) -> None:
        self.calls.append(args)


class _DummyNode:
    def __init__(self) -> None:
        self.id = "dummy-node"
        self.current_topology = Topology()
        self.current_topology.update_node(
            "node-a",
            DeviceCapabilities(
                model="TestBox",
                chip="CPU",
                memory=16384,
                flops=DeviceFlops(fp32=10.0, fp16=20.0, int8=40.0),
            ),
        )
        self.current_topology.add_edge("node-a", "node-b", "Ethernet (eth0)")
        self.on_token = _EventHook()
        self.on_opaque_status = _EventHook()
        self.last_prompt_state = None
        self.last_tensor_state = None

    async def process_prompt(self, shard, prompt, request_id, inference_state):
        self.last_prompt_state = (shard, prompt, request_id, inference_state)
        if np is None:
            return None
        return np.array([len(prompt), shard.start_layer, shard.end_layer], dtype=np.int32)

    async def process_tensor(self, shard, tensor, request_id, inference_state):
        self.last_tensor_state = (shard, request_id, inference_state)
        return tensor * 2.0

    async def process_example(self, shard, example, target, length, train, request_id):
        loss = float(np.mean((example - target) ** 2))
        if train and not shard.is_first_layer():
            grad = (example - target).astype(np.float32)
            return loss, grad
        return loss

    async def process_loss(self, shard, tensor, request_id):
        return tensor + 1.0


def test_zap_frame_wire_layout():
    """Verify exact 4B magic 'ZAP\\x01' + 4B big-endian length + payload framing."""
    payload = b"hello-zap"
    frame = encode_frame(payload)

    assert frame[:4] == b"ZAP\x01"
    assert frame[:4] == ZAP_MAGIC
    assert struct.unpack(">I", frame[4:8])[0] == len(payload)
    assert frame[8:] == payload

    decoded, rest = decode_frame(frame + b"tail")
    assert decoded == payload
    assert rest == b"tail"


def test_zap_frame_validation_errors():
    """Verify invalid magic and truncated frames raise ValueError."""
    with pytest.raises(ValueError, match="Invalid ZAP magic"):
        decode_frame(b"GRPC\x00\x00\x00\x01x")

    with pytest.raises(ValueError, match="Incomplete ZAP frame header"):
        decode_frame(b"ZAP")

    with pytest.raises(ValueError, match="Incomplete ZAP frame payload"):
        decode_frame(b"ZAP\x01\x00\x00\x00\x10short")


def test_zap_message_binary_attachments():
    """Verify header + raw binary attachments round-trip cleanly."""
    payload = encode_message({"action": "ping", "seq": 7}, [b"\x01\x02", b"\x03\x04"])
    header, binary = decode_message(payload)
    assert header == {"action": "ping", "seq": 7}
    assert bytes(binary) == b"\x01\x02\x03\x04"


@pytest.mark.asyncio
async def test_zap_tcp_connect_disconnect_and_custom_handlers():
    """Verify ZapServer + ZapPeerHandle lifecycle and custom RPC handlers over TCP."""
    server = ZapServer(node_id="node-tcp", host="127.0.0.1", port=0)

    async def handle_echo(req):
        return {"success": True, "echo": req.get("msg"), "node_id": server.node_id}

    server.register_handler("echo", handle_echo)
    await server.start()
    assert server.is_running
    assert server.port > 0

    peer = ZapPeerHandle(
        "node-tcp",
        f"127.0.0.1:{server.port}",
        "loopback",
        UNKNOWN_DEVICE_CAPABILITIES,
    )

    try:
        assert not await peer.is_connected()
        await peer.connect()
        assert await peer.is_connected()
        assert await peer.health_check()

        resp = await peer.send_request({"action": "echo", "msg": "zap-only"})
        assert resp == {"success": True, "echo": "zap-only", "node_id": "node-tcp"}

        # Stopping the server must make the connected peer detect disconnect immediately.
        await server.stop()
        assert not await peer.is_connected()
        assert not await peer.health_check()
    finally:
        await peer.disconnect()
        await server.stop()


@pytest.mark.asyncio
async def test_zap_unix_socket_round_trip(tmp_path: Path):
    """Verify ZapServer + ZapPeerHandle round-trip over Unix domain sockets."""
    sock_path = str(tmp_path / "hanzo-network.zap.sock")
    server = ZapServer(node_id="node-unix", unix_socket=sock_path)

    async def handle_sum(req):
        return {"success": True, "sum": sum(req["values"])}

    server.register_handler("sum", handle_sum)
    await server.start()

    peer = ZapPeerHandle(
        "node-unix",
        f"unix://{sock_path}",
        "uds",
        UNKNOWN_DEVICE_CAPABILITIES,
    )

    try:
        await peer.connect()
        assert await peer.is_connected()
        assert await peer.health_check()

        resp = await peer.send_request({"action": "sum", "values": [10, 20, 12]})
        assert resp == {"success": True, "sum": 42}
    finally:
        await peer.disconnect()
        await server.stop()


@pytest.mark.asyncio
async def test_zap_node_rpc_full_round_trip():
    """Verify full PeerHandle RPC surface (prompt, tensor, example, loss, topology, result, status)."""
    if np is None:
        pytest.skip("numpy not installed")

    node = _DummyNode()
    server = ZapServer(node, "127.0.0.1", 0)
    await server.start()

    peer = ZapPeerHandle(
        "dummy-node",
        f"127.0.0.1:{server.port}",
        "loopback",
        UNKNOWN_DEVICE_CAPABILITIES,
    )

    shard_first = Shard(model_id="zen-4", start_layer=0, end_layer=7, n_layers=16)
    shard_mid = Shard(model_id="zen-4", start_layer=8, end_layer=15, n_layers=16)

    try:
        await peer.connect()
        assert await peer.health_check()

        # send_prompt with inference_state containing tensor, tensor list, and scalar metadata
        state = {
            "kv": np.array([[1.0, 2.0], [3.0, 4.0]], dtype=np.float32),
            "cache": [
                np.array([1, 2], dtype=np.int64),
                np.array([3, 4], dtype=np.int64),
            ],
            "step": 3,
        }
        prompt_out = await peer.send_prompt(
            shard_first, "hello zap", inference_state=state, request_id="req-1"
        )
        assert np.array_equal(prompt_out, np.array([9, 0, 7], dtype=np.int32))
        _, got_prompt, got_req_id, got_state = node.last_prompt_state
        assert got_prompt == "hello zap"
        assert got_req_id == "req-1"
        assert got_state["step"] == 3
        assert np.allclose(got_state["kv"], state["kv"])
        assert len(got_state["cache"]) == 2
        assert np.array_equal(got_state["cache"][1], state["cache"][1])

        # send_tensor
        arr = np.arange(6, dtype=np.float32).reshape(2, 3)
        tensor_out = await peer.send_tensor(shard_mid, arr, request_id="req-2")
        assert tensor_out.shape == (2, 3)
        assert tensor_out.dtype == np.float32
        assert np.allclose(tensor_out, arr * 2.0)

        # send_example (eval)
        ex = np.array([2.0, 4.0], dtype=np.float32)
        tgt = np.array([1.0, 2.0], dtype=np.float32)
        length = np.array([2], dtype=np.int32)
        eval_loss = await peer.send_example(
            shard_first, ex, tgt, length, train=False, request_id="req-3"
        )
        assert pytest.approx(eval_loss) == 2.5

        # send_example (train, non-first layer -> returns (loss, grads))
        train_loss, grads = await peer.send_example(
            shard_mid, ex, tgt, length, train=True, request_id="req-4"
        )
        assert pytest.approx(train_loss) == 2.5
        assert np.allclose(grads, np.array([1.0, 2.0], dtype=np.float32))

        # send_loss
        loss_out = await peer.send_loss(shard_mid, arr, request_id="req-5")
        assert np.allclose(loss_out, arr + 1.0)

        # collect_topology
        topo = await peer.collect_topology(visited={"self"}, max_depth=3)
        assert "node-a" in topo.nodes
        assert topo.nodes["node-a"].model == "TestBox"
        assert topo.nodes["node-a"].flops.fp16 == 20.0
        assert "node-a" in topo.peer_graph
        edges = list(topo.peer_graph["node-a"])
        assert len(edges) == 1
        assert edges[0].to_id == "node-b"

        # send_result (token list + tensor)
        await peer.send_result("req-6", [101, 102, 103], is_finished=False)
        img = np.array([[5, 6], [7, 8]], dtype=np.uint8)
        await peer.send_result("req-7", img, is_finished=True)
        assert len(node.on_token.calls) == 2
        assert node.on_token.calls[0] == ("req-6", [101, 102, 103], False)
        assert node.on_token.calls[1][0] == "req-7"
        assert np.array_equal(node.on_token.calls[1][1], img)
        assert node.on_token.calls[1][2] is True

        # send_opaque_status
        await peer.send_opaque_status("req-8", "running")
        assert node.on_opaque_status.calls == [("req-8", "running")]
    finally:
        await peer.disconnect()
        await server.stop()


@pytest.mark.asyncio
async def test_distributed_network_serves_zap_requests():
    """Verify DistributedNetwork exposes list_agents over its native ZapServer."""
    agent = create_agent(name="zap_agent", description="Test ZAP agent")
    network = create_distributed_network(
        agents=[agent],
        name="zap-net",
        node_id="zap-node-1",
        listen_port=0,
        broadcast_port=15699,
    )
    await network.start(wait_for_peers=0)
    assert network.zap_server is not None
    assert network.zap_server.port > 0

    peer = ZapPeerHandle(
        "zap-node-1",
        f"127.0.0.1:{network.zap_server.port}",
        "local",
        UNKNOWN_DEVICE_CAPABILITIES,
    )
    try:
        assert await peer.health_check()
        resp = await peer.send_request({"action": "list_agents"})
        assert resp["success"] is True
        assert resp["node_id"] == "zap-node-1"
        assert any(a["name"] == "zap_agent" for a in resp["agents"])
    finally:
        await peer.disconnect()
        await network.stop()
