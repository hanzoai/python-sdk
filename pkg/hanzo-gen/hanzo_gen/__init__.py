"""Python conformance sketch of the hanzoai/gen harness kernels.

Rust (hanzoai/gen, the ``hanzo`` CLI) is authoritative. These modules pass the same
language-neutral spec (``hanzo_gen.spec``): fixtures vendored from hanzoai/gen ``spec/``
and pinned by hash. Scoring is not here: the cloud's eval service is the one producer of a score.
"""

__all__ = ["autopilot", "budget", "identity", "receipt", "retry", "spec", "split", "sse"]
