# hanzo-tools-repl

Persistent stateful workspace REPL tool aligned with `hanzoai/mcp` and `hanzoai/gen`.

## Supported Languages

Canonical `lang` enum (default `"py"`, explicitly rejecting `"p"` and unknown identifiers):

| `lang` | Runtime | Optional Jupyter Kernel |
|---|---|---|
| `py` (default) | Persistent Python 3 worker | `python3` (`ipykernel`) |
| `ts` | Persistent Node.js TypeScript worker | `tslab` |
| `js` | Persistent Node.js VM worker | `tslab` |
| `rs` | Cached `rustc` scratch runner | `evcxr` |
| `go` | Cached `go run` scratch runner | `gophernotes` |
| `cpp` | Cached `c++ -std=c++17` scratch runner | `xcpp17` |
| `sh` | Persistent `/bin/sh` subshell | `bash` (`bash_kernel`) |

## Usage

```python
from hanzo_tools.repl import ReplTool

repl = ReplTool()

# Defaults to lang="py" and keeps bindings warm across turns
await repl.call(code="x = 21\nx * 2")
await repl.call(code="x + 8")

# Reset session state
await repl.call(code="'x' in globals()", reset=True)

# Shell session
await repl.call(lang="sh", code="export HZ_VAR=ok && printf '%s' \"$HZ_VAR\"")

# Clean up persistent workers
await repl.aclose()
```

## License

MIT - Hanzo Industries Inc
