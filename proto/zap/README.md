# ZAP Protocol: MCP Superset for Agentic Operations

ZAP (Zero-latency Agent Protocol) extends MCP with capabilities for:
- **Interactive Sessions**: REPL/notebook execution across languages
- **Streaming**: Real-time output for long-running operations
- **IDE Integration**: Full editor control (VS Code, JetBrains, Neovim)
- **Browser DevTools**: Console, network, debugger control
- **Extension Bridge**: Browser/IDE extension communication

## Protocol Versions

| Version | MCP Compat | Features |
|---------|------------|----------|
| 1.0.0 | 2025-06-18 | Full MCP + REPL + Browser + IDE |

## Wire Formats

ZAP uses native binary wire framing with zero protobuf, zero gRPC, and zero `.proto` / `protoc` code generation:

- **Canonical Zero-Copy Wire (`ZAP\x00`)**: 4-byte little-endian length prefix + 16-byte aligned binary header (`magic = "ZAP\x00"`, `version`, `flags`, `root_offset`, `size`) + out-of-line 8-byte-aligned objects (`hanzo-zap` / `zap.wire`).
- **Length-Prefixed Peer Framing (`ZAP\x01`)**: `4B magic "ZAP\x01" + 4B big-endian length + payload` over TCP or Unix domain sockets for lightweight zero-dependency peer-to-peer RPC (`hanzo-network`).
- **Bridge / MCP Compatibility**: JSON-RPC 2.0 over WebSocket / stdio for browser and IDE extensions.

## Message Types

### Tool Execution (MCP Compatible)
```json
{
  "id": "1",
  "method": "tools/call",
  "params": {
    "name": "read",
    "arguments": {"file_path": "/path/to/file"}
  }
}
```

### REPL Session
```json
{
  "id": "1",
  "method": "repl/eval",
  "params": {
    "session_id": "py_abc123",
    "language": "python",
    "code": "x = 1 + 1\nprint(x)",
    "stream_output": true
  }
}
```

### Browser Console
```json
{
  "id": "1",
  "method": "browser/console",
  "params": {
    "action": "evaluate",
    "code": "document.title"
  }
}
```

### IDE Control
```json
{
  "id": "1",
  "method": "ide/command",
  "params": {
    "action": "rename",
    "line": 10,
    "column": 5,
    "new_name": "betterName"
  }
}
```

### Streaming
```json
{
  "id": "1",
  "method": "stream/start",
  "params": {
    "type": "repl_output",
    "session_id": "py_abc123"
  }
}
```

## Capabilities

### REPL Languages
- Python (ipykernel)
- Node.js/TypeScript (tslab)
- Bash (bash_kernel)
- Ruby, Go, Rust, Julia (with kernels)

### Browser Actions
- JavaScript evaluation
- Console message capture
- Network interception
- DOM manipulation
- Debugger control

### IDE Actions
- File operations (open, save, close)
- Editor operations (select, insert, replace)
- Navigation (go to definition, find references)
- Refactoring (rename, format, extract)
- Terminal control
- Diagnostics and quick fixes

## Extension Bridge

ZAP communicates with browser/IDE extensions via WebSocket:

| Extension | Port | Protocol |
|-----------|------|----------|
| Browser | 9224 | HTTP/WS |
| VS Code | 9225 | WebSocket |
| Cursor | 9226 | WebSocket |
| Windsurf | 9227 | WebSocket |
| Neovim | 9228 | WebSocket |

## Native Wire Framing & SDKs

ZAP defines its binary wire layout directly in native SDK codecs — there are no `.proto` files, no `protoc` build steps, and no protobuf/gRPC runtime dependencies:

- Python: `pip install hanzo-zap`
- TypeScript: `npm install @hanzo/zap`
- Go: `go get github.com/hanzoai/zap`
- Rust: `cargo add hanzo-zap`

## Usage with hanzo-mcp

ZAP is fully integrated into hanzo-mcp tools:

```python
# REPL evaluation
repl(action="eval", code="print('hello')", language="python")

# Browser console
browser(action="console")
browser(action="evaluate", code="document.title")

# IDE control
ide(action="open", path="/src/main.py")
ide(action="rename", new_name="newFunc", line=10, column=5)
```

## Compared to MCP

| Feature | MCP | ZAP |
|---------|-----|-----|
| Tool calls | ✓ | ✓ |
| Resources | ✓ | ✓ |
| Prompts | ✓ | ✓ |
| Streaming | ✗ | ✓ |
| REPL sessions | ✗ | ✓ |
| IDE integration | ✗ | ✓ |
| Browser DevTools | ✗ | ✓ |
| Binary protocol | ✗ | ✓ (Native ZAP wire) |
| Extension bridge | ✗ | ✓ |

## License

MIT - Hanzo Industries Inc
