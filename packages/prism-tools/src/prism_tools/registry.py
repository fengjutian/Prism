"""Discover tools independently of host permissions. Execution requires an explicit reader."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from types import MappingProxyType

from .files import inspect_files
from .metadata import CATALOGS, FAMILY_BY_NAME, KITS_BY_NAME, SEARCH_ALIASES
from .search import score

_FILE_TOOLS = frozenset({"file.checksum", "file.compare", "file.duplicates"})


@dataclass(frozen=True, slots=True)
class ToolDefinition:
    name: str
    category: str
    kits: tuple[str, ...]
    aliases: tuple[str, ...]
    description: str
    arguments: tuple[str, ...] | None
    read_only: bool | None
    portable: bool


def _definitions():
    declarations = {name: spec for tools, _, _ in CATALOGS for name, spec in tools.items()}
    for name, family in FAMILY_BY_NAME.items():
        desc, fields, read_only = declarations.get(name, ("", None, None))
        yield ToolDefinition(
            name,
            family.category,
            KITS_BY_NAME[name],
            SEARCH_ALIASES[name],
            desc,
            tuple(fields.split()) if fields is not None else None,
            read_only,
            name in _FILE_TOOLS,
        )


_INDEX = MappingProxyType({item.name: item for item in _definitions()})


class ToolRegistry:
    """A read-only catalog. Hosts may supply an allowlist to restrict visibility."""

    def __init__(self, *, allowed: Iterable[str] | None = None):
        self._allowed = frozenset(allowed) if allowed is not None else _INDEX.keys()

    def describe(self, name: str) -> ToolDefinition:
        if name not in self._allowed:
            raise KeyError(name)
        return _INDEX[name]

    def list(self, *, kit: str | None = None, category: str | None = None) -> list[ToolDefinition]:
        return [
            tool
            for tool in _INDEX.values()
            if tool.name in self._allowed
            and (kit is None or kit in tool.kits)
            and (category is None or category == tool.category)
        ]

    def search(self, query: str, *, limit: int = 10, kit: str | None = None) -> list[ToolDefinition]:
        if limit < 0:
            raise ValueError("limit must be non-negative")
        ranked = [(score(query, t.name, t.description), t) for t in self.list(kit=kit)]
        ranked.sort(key=lambda entry: -entry[0])
        return [t for weight, t in ranked if weight > 0][:limit]

    def execute(self, name: str, arguments: dict, *, read_bytes: Callable[[str], bytes]) -> dict:
        """The caller must authorize every read. No default filesystem access."""
        tool = self.describe(name)
        if not tool.portable:
            raise NotImplementedError(f"{name} requires a host executor")
        if set(arguments) != set(tool.arguments or ()):
            raise ValueError("Unexpected or missing arguments")
        paths = arguments.get("paths", arguments.get("files", [arguments.get("path")]))
        if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p for p in paths):
            raise ValueError("Expected non-empty path strings")
        if name == "file.compare" and len(paths) != 2:
            raise ValueError("Comparison requires two paths")
        return inspect_files(name.split(".", 1)[1], arguments, read_bytes)
