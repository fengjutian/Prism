"""prism-memory: pluggable memory system for LLM agents."""

from __future__ import annotations

from functools import partial
from importlib import import_module
from typing import TYPE_CHECKING

from prism_memory.core import Memory
from prism_memory.types import (
    MemoryNode,
    ThreadState,
    ThreadSummary,
)

_load_service = partial(import_module, "prism_memory.service")


try:
    from prism_memory._version import __version__
except ImportError:
    # Keep a metadata fallback for unusual source layouts where the package
    # version module is unavailable.
    try:
        from importlib.metadata import PackageNotFoundError, version

        __version__ = version("prism-memory")
    except PackageNotFoundError:
        # Source checkout without an installed distribution.
        __version__ = "0.0.0+unknown"

if TYPE_CHECKING:
    # Type-checker-visible without paying the import at runtime.
    from prism_memory.service import MemoryService


def __getattr__(name: str) -> object:
    """Lazily expose :class:`MemoryService` (PEP 562).

    ``MemoryService`` pulls in the bridge + extraction + CLI stack, so importing
    it eagerly here would (a) make ``import prism_memory`` heavy and (b) create
    a circular import via ``cli`` reading ``__version__`` back from this module.
    Loading it on first attribute access keeps the top-level package light.
    """
    if name == "MemoryService":
        MemoryService = _load_service().MemoryService

        return MemoryService
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "Memory",
    "MemoryNode",
    "MemoryService",
    "ThreadState",
    "ThreadSummary",
    "__version__",
]
