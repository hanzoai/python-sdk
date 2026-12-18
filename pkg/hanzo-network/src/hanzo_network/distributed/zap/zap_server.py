"""Native ZAP asyncio peer-to-peer server for hanzo-network.

Speaks native ZAP\\x01 length-prefixed framing over TCP or Unix domain sockets.
Zero protobuf, zero gRPC, zero external dependencies.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import socket
from typing import Any, Callable

from ...helpers import DEBUG
from ...inference.shard import Shard
from ..server import Server
from .wire import (
    decode_message,
    encode_message,
    pack_tensor,
    read_frame,
    unpack_inference_state,
    unpack_tensor,
    write_frame,
)


class ZapServer(Server):
    """Asyncio TCP/Unix server speaking native ZAP\\x01 framed RPC.

    Supports both:
    - Distributed inference/topology node RPC: ``ZapServer(node, host, port)``
    - Distributed agent network RPC with registered action handlers:
      ``ZapServer(node_id="node-1", port=5678)``
    - Unix domain socket transport: ``ZapServer(node=..., unix_socket="/tmp/node.sock")``
    """

    def __init__(
        self,
        node: Any | None = None,
        host: str = "127.0.0.1",
        port: int = 5678,
        *,
        node_id: str | None = None,
        unix_socket: str | None = None,
    ) -> None:
        self.node = node
        self.host = host
        self.port = port
        raw_node_id = node_id if node_id is not None else getattr(node, "id", None)
        self.node_id = raw_node_id if isinstance(raw_node_id, str) else "zap-node"
        self.unix_socket = unix_socket
        self.is_running = False
        self.handlers: dict[str, Callable[..., Any]] = {
            "health_check": self._handle_health_check,
            "list_agents": self._handle_list_agents,
            "execute_agent": self._handle_execute_agent,
            "send_prompt": self._handle_send_prompt,
            "send_tensor": self._handle_send_tensor,
            "send_example": self._handle_send_example,
            "send_loss": self._handle_send_loss,
            "collect_topology": self._handle_collect_topology,
            "send_result": self._handle_send_result,
            "send_opaque_status": self._handle_send_opaque_status,
        }
        self._server: asyncio.AbstractServer | None = None
        self._clients: set[asyncio.StreamWriter] = set()
        self._client_tasks: set[asyncio.Task[Any]] = set()

    @property
    def address(self) -> str:
        """Return the bound ZAP endpoint address."""
        if self.unix_socket:
            return f"unix://{self.unix_socket}"
        return f"{self.host}:{self.port}"

    async def start(self) -> None:
        """Start listening for native ZAP\\x01 connections."""
        if self.is_running:
            return

        if self.unix_socket:
            if os.path.exists(self.unix_socket):
                os.unlink(self.unix_socket)
            self._server = await asyncio.start_unix_server(
                self._handle_client, path=self.unix_socket
            )
        else:
            self._server = await asyncio.start_server(
                self._handle_client,
                host=self.host,
                port=self.port,
                reuse_address=True,
            )
            if self._server.sockets:
                sockname = self._server.sockets[0].getsockname()
                if isinstance(sockname, tuple) and len(sockname) >= 2:
                    self.port = int(sockname[1])

        self.is_running = True
        if DEBUG >= 1:
            print(f"ZAP server started for node {self.node_id} on {self.address}")

    async def stop(self) -> None:
        """Stop the ZAP server and close all active peer connections."""
        self.is_running = False

        # Close all connected client transports first so peers detect EOF immediately.
        clients = list(self._clients)
        self._clients.clear()
        for writer in clients:
            try:
                writer.close()
            except Exception:
                pass

        tasks = list(self._client_tasks)
        self._client_tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        for writer in clients:
            try:
                await writer.wait_closed()
            except Exception:
                pass

        if self._server is not None:
            server = self._server
            self._server = None
            server.close()
            try:
                await server.wait_closed()
            except asyncio.CancelledError:
                pass

        if self.unix_socket and os.path.exists(self.unix_socket):
            try:
                os.unlink(self.unix_socket)
            except OSError:
                pass

        if DEBUG >= 1:
            print(f"ZAP server stopped for node {self.node_id}")

    def register_handler(self, action: str, handler: Callable[..., Any]) -> None:
        """Register an async or sync handler for a ZAP action."""
        self.handlers[action] = handler

    async def handle_request(
        self, request: dict[str, Any], binary: memoryview | None = None
    ) -> dict[str, Any]:
        """Handle an in-process request dict (returns the JSON response dict)."""
        header, _ = await self._dispatch_wire(
            request, binary if binary is not None else memoryview(b"")
        )
        return header

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        sock = writer.get_extra_info("socket")
        if sock is not None and sock.family in (socket.AF_INET, socket.AF_INET6):
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass

        task = asyncio.current_task()
        self._clients.add(writer)
        if task is not None:
            self._client_tasks.add(task)

        try:
            while self.is_running:
                try:
                    payload = await read_frame(reader)
                except (
                    asyncio.IncompleteReadError,
                    ConnectionResetError,
                    BrokenPipeError,
                    EOFError,
                ):
                    break

                try:
                    header, binary = decode_message(payload)
                    resp_header, resp_blobs = await self._dispatch_wire(header, binary)
                except Exception as exc:
                    resp_header = {"success": False, "error": str(exc)}
                    resp_blobs = []

                try:
                    await write_frame(writer, encode_message(resp_header, resp_blobs))
                except (ConnectionResetError, BrokenPipeError, OSError):
                    break
        except asyncio.CancelledError:
            pass
        finally:
            self._clients.discard(writer)
            if task is not None:
                self._client_tasks.discard(task)
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def _dispatch_wire(
        self, header: dict[str, Any], binary: memoryview
    ) -> tuple[dict[str, Any], list[bytes]]:
        if not self.is_running:
            return {"success": False, "error": "Server not running"}, []

        action = header.get("action")
        if not action:
            return {"success": False, "error": "No action specified"}, []

        handler = self.handlers.get(action)
        if handler is None:
            return {"success": False, "error": f"Unknown action: {action}"}, []

        try:
            sig = inspect.signature(handler)
            if len(sig.parameters) >= 2:
                result = handler(header, binary)
            else:
                result = handler(header)
            if inspect.isawaitable(result):
                result = await result

            if (
                isinstance(result, tuple)
                and len(result) == 2
                and isinstance(result[0], dict)
                and isinstance(result[1], list)
            ):
                return result
            if isinstance(result, dict):
                return result, []
            return {"success": True, "result": result}, []
        except Exception as exc:
            return {"success": False, "error": f"Handler error: {exc}"}, []

    # ── Default & Node RPC handlers ──────────────────────────────────────

    async def _handle_health_check(
        self, request: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "success": True,
            "healthy": True,
            "is_healthy": True,
            "node_id": self.node_id,
        }

    async def _handle_list_agents(self, request: dict[str, Any]) -> dict[str, Any]:
        return {"success": True, "agents": [], "node_id": self.node_id}

    async def _handle_execute_agent(self, request: dict[str, Any]) -> dict[str, Any]:
        return {"success": False, "error": "Not implemented"}

    def _require_node(self) -> Any:
        if self.node is None:
            raise RuntimeError("ZapServer was initialized without a Node instance")
        return self.node

    @staticmethod
    def _parse_shard(shard_dict: dict[str, Any]) -> Shard:
        return Shard(
            model_id=shard_dict["model_id"],
            start_layer=int(shard_dict["start_layer"]),
            end_layer=int(shard_dict["end_layer"]),
            n_layers=int(shard_dict["n_layers"]),
        )

    async def _handle_send_prompt(
        self, request: dict[str, Any], binary: memoryview
    ) -> tuple[dict[str, Any], list[bytes]]:
        node = self._require_node()
        shard = self._parse_shard(request["shard"])
        prompt = request["prompt"]
        request_id = request.get("request_id")
        inference_state = unpack_inference_state(request.get("inference_state"), binary)

        result = await node.process_prompt(shard, prompt, request_id, inference_state)
        blobs: list[bytes] = []
        tensor_desc = None
        if result is not None:
            tensor_desc, _ = pack_tensor(result, blobs, 0)
        return {"success": True, "tensor": tensor_desc}, blobs

    async def _handle_send_tensor(
        self, request: dict[str, Any], binary: memoryview
    ) -> tuple[dict[str, Any], list[bytes]]:
        node = self._require_node()
        shard = self._parse_shard(request["shard"])
        tensor = unpack_tensor(request["tensor"], binary)
        request_id = request.get("request_id")
        inference_state = unpack_inference_state(request.get("inference_state"), binary)

        result = await node.process_tensor(shard, tensor, request_id, inference_state)
        blobs: list[bytes] = []
        tensor_desc = None
        if result is not None:
            tensor_desc, _ = pack_tensor(result, blobs, 0)
        return {"success": True, "tensor": tensor_desc}, blobs

    async def _handle_send_example(
        self, request: dict[str, Any], binary: memoryview
    ) -> tuple[dict[str, Any], list[bytes]]:
        node = self._require_node()
        shard = self._parse_shard(request["shard"])
        example = unpack_tensor(request["example"], binary)
        target = unpack_tensor(request["target"], binary)
        length = unpack_tensor(request["length"], binary)
        train = bool(request.get("train", False))
        request_id = request.get("request_id")

        blobs: list[bytes] = []
        if train and not shard.is_first_layer():
            loss, grad = await node.process_example(
                shard, example, target, length, train, request_id
            )
            grad_desc, _ = pack_tensor(grad, blobs, 0)
            return {"success": True, "loss": float(loss), "grads": grad_desc}, blobs
        loss = await node.process_example(
            shard, example, target, length, train, request_id
        )
        return {"success": True, "loss": float(loss), "grads": None}, blobs

    async def _handle_send_loss(
        self, request: dict[str, Any], binary: memoryview
    ) -> tuple[dict[str, Any], list[bytes]]:
        node = self._require_node()
        shard = self._parse_shard(request["shard"])
        tensor = unpack_tensor(request["tensor"], binary)
        request_id = request.get("request_id")

        process_fn = getattr(node, "process_loss", node.process_tensor)
        result = await process_fn(shard, tensor, request_id)
        blobs: list[bytes] = []
        tensor_desc = None
        if result is not None:
            tensor_desc, _ = pack_tensor(result, blobs, 0)
        return {"success": True, "tensor": tensor_desc}, blobs

    async def _handle_collect_topology(
        self, request: dict[str, Any]
    ) -> dict[str, Any]:
        node = self._require_node()
        topology = node.current_topology
        nodes = {
            node_id: {
                "model": cap.model,
                "chip": cap.chip,
                "memory": cap.memory,
                "flops": {
                    "fp32": cap.flops.fp32,
                    "fp16": cap.flops.fp16,
                    "int8": cap.flops.int8,
                },
            }
            for node_id, cap in topology.nodes.items()
        }
        peer_graph = {
            node_id: [
                {"to_id": conn.to_id, "description": conn.description}
                for conn in connections
            ]
            for node_id, connections in topology.peer_graph.items()
        }
        return {"success": True, "nodes": nodes, "peer_graph": peer_graph}

    async def _handle_send_result(
        self, request: dict[str, Any], binary: memoryview
    ) -> dict[str, Any]:
        node = self._require_node()
        request_id = request["request_id"]
        is_finished = bool(request.get("is_finished", False))
        tensor_desc = request.get("tensor")
        if tensor_desc:
            result: Any = unpack_tensor(tensor_desc, binary)
        else:
            result = list(request.get("result", []))
        node.on_token.trigger_all(request_id, result, is_finished)
        return {"success": True}

    async def _handle_send_opaque_status(
        self, request: dict[str, Any]
    ) -> dict[str, Any]:
        node = self._require_node()
        node.on_opaque_status.trigger_all(request["request_id"], request["status"])
        return {"success": True}
