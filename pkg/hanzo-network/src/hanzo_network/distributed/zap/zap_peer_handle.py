"""Native ZAP asyncio peer handle for hanzo-network.

Implements the PeerHandle interface over TCP or Unix domain sockets using
native ZAP\\x01 length-prefixed framing. Zero protobuf, zero gRPC, zero external deps.
"""

from __future__ import annotations

import asyncio
import socket
from typing import Any

from ...helpers import DEBUG
from ...inference.shard import Shard
from ...topology.device_capabilities import (
    UNKNOWN_DEVICE_CAPABILITIES,
    DeviceCapabilities,
    DeviceFlops,
)
from ...topology.topology import Topology
from ..peer_handle import PeerHandle
from .wire import (
    decode_message,
    encode_message,
    np,
    pack_inference_state,
    pack_tensor,
    parse_address,
    read_frame,
    unpack_tensor,
    write_frame,
)


class ZapPeerHandle(PeerHandle):
    """PeerHandle implementation using native ZAP\\x01 framed asyncio streams."""

    def __init__(
        self,
        _id: str,
        address: str,
        desc: str = "",
        device_capabilities: DeviceCapabilities | None = None,
        *,
        connect_timeout: float = 10.0,
        request_timeout: float = 30.0,
    ) -> None:
        self._id = _id
        self.address = address
        self.desc = desc
        self._device_capabilities = (
            device_capabilities
            if device_capabilities is not None
            else UNKNOWN_DEVICE_CAPABILITIES
        )
        self.connect_timeout = connect_timeout
        self.request_timeout = request_timeout
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._io_lock = asyncio.Lock()

    def id(self) -> str:
        return self._id

    def addr(self) -> str:
        return self.address

    def description(self) -> str:
        return self.desc

    def device_capabilities(self) -> DeviceCapabilities:
        return self._device_capabilities

    async def _open_stream(
        self, timeout: float
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        kind, target = parse_address(self.address)
        if kind == "unix":
            return await asyncio.wait_for(
                asyncio.open_unix_connection(path=target),
                timeout=timeout,
            )
        host, port = target
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host=host, port=port),
            timeout=timeout,
        )
        sock = writer.get_extra_info("socket")
        if sock is not None and sock.family in (socket.AF_INET, socket.AF_INET6):
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
        return reader, writer

    async def connect(self) -> None:
        """Open a TCP or Unix domain socket connection to the remote ZapServer."""
        await self.disconnect()
        self._reader, self._writer = await self._open_stream(self.connect_timeout)

    async def is_connected(self) -> bool:
        """Return True if the underlying ZAP stream is still open."""
        if self._reader is None or self._writer is None:
            return False
        if self._writer.is_closing() or self._reader.at_eof():
            await self.disconnect()
            return False

        # Yield once to the event loop so any peer-side FIN/EOF already queued on
        # the transport selector updates StreamReader.at_eof().
        await asyncio.sleep(0)
        if self._reader is None or self._writer is None:
            return False
        if self._writer.is_closing() or self._reader.at_eof():
            await self.disconnect()
            return False
        return True

    async def disconnect(self) -> None:
        """Close the underlying ZAP stream."""
        writer = self._writer
        self._reader = None
        self._writer = None
        if writer is not None:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def _ensure_connected(self) -> None:
        if not await self.is_connected():
            try:
                await asyncio.wait_for(self.connect(), timeout=self.connect_timeout)
            except asyncio.TimeoutError:
                if DEBUG >= 2:
                    print(f"ZAP connection timeout for {self._id}@{self.address}")
                await self.disconnect()
                raise

    async def _call(
        self,
        header: dict[str, Any],
        blobs: list[bytes] | None = None,
        *,
        timeout: float | None = None,
    ) -> tuple[dict[str, Any], memoryview]:
        """Send one ZAP request frame and await its paired response frame."""
        effective_timeout = self.request_timeout if timeout is None else timeout
        async with self._io_lock:
            await self._ensure_connected()
            assert self._reader is not None and self._writer is not None
            payload = encode_message(header, blobs or ())
            try:
                await asyncio.wait_for(
                    write_frame(self._writer, payload),
                    timeout=effective_timeout,
                )
                resp_payload = await asyncio.wait_for(
                    read_frame(self._reader),
                    timeout=effective_timeout,
                )
            except Exception:
                await self.disconnect()
                raise
            return decode_message(resp_payload)

    async def send_request(
        self, request: dict[str, Any], timeout: float | None = None
    ) -> dict[str, Any]:
        """Send an arbitrary action request dict over ZAP and return the response dict."""
        resp_header, _ = await self._call(request, timeout=timeout)
        return resp_header

    async def health_check(self) -> bool:
        try:
            if await self.is_connected():
                resp, _ = await self._call({"action": "health_check"}, timeout=5.0)
                return bool(resp.get("is_healthy") or resp.get("healthy"))

            # Probe on a short-lived ZAP stream without mutating persistent
            # connection state (discovery runs health_check before connect()).
            reader, writer = await self._open_stream(timeout=5.0)
            try:
                payload = encode_message({"action": "health_check"})
                await asyncio.wait_for(write_frame(writer, payload), timeout=5.0)
                resp_payload = await asyncio.wait_for(read_frame(reader), timeout=5.0)
                resp, _ = decode_message(resp_payload)
                return bool(resp.get("is_healthy") or resp.get("healthy"))
            finally:
                try:
                    writer.close()
                    await writer.wait_closed()
                except Exception:
                    pass
        except asyncio.TimeoutError:
            return False
        except Exception:
            if DEBUG >= 4:
                print(f"ZAP health check failed for {self._id}@{self.address}.")
            return False

    async def send_prompt(
        self,
        shard: Shard,
        prompt: str,
        inference_state: dict | None = None,
        request_id: str | None = None,
    ) -> Any | None:
        blobs: list[bytes] = []
        state_desc, _ = pack_inference_state(inference_state, blobs, 0)
        resp, binary = await self._call(
            {
                "action": "send_prompt",
                "shard": shard.to_dict(),
                "prompt": prompt,
                "request_id": request_id,
                "inference_state": state_desc,
            },
            blobs,
        )
        if not resp.get("success", False):
            raise RuntimeError(resp.get("error", "send_prompt failed"))
        return unpack_tensor(resp.get("tensor"), binary)

    async def send_tensor(
        self,
        shard: Shard,
        tensor: Any,
        inference_state: dict | None = None,
        request_id: str | None = None,
    ) -> Any | None:
        blobs: list[bytes] = []
        tensor_desc, offset = pack_tensor(tensor, blobs, 0)
        state_desc, _ = pack_inference_state(inference_state, blobs, offset)
        resp, binary = await self._call(
            {
                "action": "send_tensor",
                "shard": shard.to_dict(),
                "tensor": tensor_desc,
                "request_id": request_id,
                "inference_state": state_desc,
            },
            blobs,
        )
        if not resp.get("success", False):
            raise RuntimeError(resp.get("error", "send_tensor failed"))
        return unpack_tensor(resp.get("tensor"), binary)

    async def send_example(
        self,
        shard: Shard,
        example: Any,
        target: Any,
        length: Any,
        train: bool,
        request_id: str | None = None,
    ) -> Any:
        blobs: list[bytes] = []
        example_desc, offset = pack_tensor(example, blobs, 0)
        target_desc, offset = pack_tensor(target, blobs, offset)
        length_desc, _ = pack_tensor(length, blobs, offset)
        resp, binary = await self._call(
            {
                "action": "send_example",
                "shard": shard.to_dict(),
                "example": example_desc,
                "target": target_desc,
                "length": length_desc,
                "train": train,
                "request_id": request_id,
            },
            blobs,
        )
        if not resp.get("success", False):
            raise RuntimeError(resp.get("error", "send_example failed"))
        loss = resp["loss"]
        if train and not shard.is_first_layer():
            grads = unpack_tensor(resp.get("grads"), binary)
            return loss, grads
        return loss

    async def send_loss(
        self, shard: Shard, tensor: Any, request_id: str | None = None
    ) -> Any | None:
        blobs: list[bytes] = []
        tensor_desc, _ = pack_tensor(tensor, blobs, 0)
        resp, binary = await self._call(
            {
                "action": "send_loss",
                "shard": shard.to_dict(),
                "tensor": tensor_desc,
                "request_id": request_id,
            },
            blobs,
        )
        if not resp.get("success", False):
            raise RuntimeError(resp.get("error", "send_loss failed"))
        return unpack_tensor(resp.get("tensor"), binary)

    async def collect_topology(self, visited: set[str], max_depth: int) -> Topology:
        resp, _ = await self._call(
            {
                "action": "collect_topology",
                "visited": list(visited),
                "max_depth": max_depth,
            }
        )
        if not resp.get("success", False):
            raise RuntimeError(resp.get("error", "collect_topology failed"))
        topology = Topology()
        for node_id, cap in resp.get("nodes", {}).items():
            flops_raw = cap.get("flops", {})
            capabilities = DeviceCapabilities(
                model=cap["model"],
                chip=cap["chip"],
                memory=cap["memory"],
                flops=DeviceFlops(
                    fp16=flops_raw["fp16"],
                    fp32=flops_raw["fp32"],
                    int8=flops_raw["int8"],
                ),
            )
            topology.update_node(node_id, capabilities)
        for node_id, connections in resp.get("peer_graph", {}).items():
            for conn in connections:
                topology.add_edge(node_id, conn["to_id"], conn.get("description"))
        return topology

    async def send_result(
        self, request_id: str, result: list[int] | Any, is_finished: bool
    ) -> None:
        blobs: list[bytes] = []
        tensor_desc = None
        token_list: list[int] = []
        if np is not None and isinstance(result, np.ndarray):
            tensor_desc, _ = pack_tensor(result, blobs, 0)
        else:
            token_list = list(result)
        resp, _ = await self._call(
            {
                "action": "send_result",
                "request_id": request_id,
                "result": token_list,
                "tensor": tensor_desc,
                "is_finished": is_finished,
            },
            blobs,
        )
        if not resp.get("success", False):
            raise RuntimeError(resp.get("error", "send_result failed"))

    async def send_opaque_status(self, request_id: str, status: str) -> None:
        resp, _ = await self._call(
            {
                "action": "send_opaque_status",
                "request_id": request_id,
                "status": status,
            },
            timeout=10.0,
        )
        if not resp.get("success", False):
            raise RuntimeError(resp.get("error", "send_opaque_status failed"))
