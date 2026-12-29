"""Discover tools independently of host permissions. Input bytes come only from an explicit reader."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from . import developer_catalog, execution, extensions, host_catalog
from .embeddings import EmbeddingConfig, RemoteEmbedding
from .metadata import CATALOGS, FAMILY_BY_NAME, KITS_BY_NAME, SEARCH_ALIASES
from .search import score


def _embedding_identity(embed):
    owner = getattr(embed, "__self__", None)
    name = getattr(owner, "name", None)
    if name:
        return str(name)
    name = getattr(embed, "__name__", None)
    return str(name) if name else type(embed).__name__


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
    declarations.update(
        {
            name: (description, fields, name not in extensions.ARTIFACTS)
            for name, (description, fields) in extensions.TOOLS.items()
        }
    )
    for name, family in FAMILY_BY_NAME.items():
        desc, fields, read_only = declarations.get(name, ("", None, None))
        if name in developer_catalog.BROWSER:
            fields = "path"
        elif name in developer_catalog.SQL:
            fields = "path " + fields
        elif name.startswith("database."):
            fields = "path"
            if name not in {"database.tables", "database.storage", "database.quick_check"}:
                fields += " table"
            if name in {"database.query", "database.explain"}:
                fields += " columns"
            read_only = True
        elif name.startswith("code.") and fields is None:
            fields = "paths symbol" if name in {"code.definition", "code.references"} else "paths"
            read_only = True
        elif name.startswith("git.") and fields is None:
            fields, read_only = "", True
        yield ToolDefinition(
            name,
            family.category,
            KITS_BY_NAME[name],
            SEARCH_ALIASES[name],
            desc,
            tuple(fields.split()) if fields is not None else None,
            read_only,
            execution.portable(name),
        )
    for name, (description, fields, read_only, category) in host_catalog.TOOLS.items():
        if name in FAMILY_BY_NAME:
            continue
        yield ToolDefinition(
            name,
            category,
            (),
            SEARCH_ALIASES[name],
            description,
            tuple(fields.split()),
            read_only,
            False,
        )


_INDEX = MappingProxyType({item.name: item for item in _definitions()})


class ToolRegistry:
    """A read-only catalog. Hosts may supply an allowlist to restrict visibility."""

    def __init__(
        self,
        *,
        allowed: Iterable[str] | None = None,
        repository=None,
        resolve_secret=None,
        embed=None,
        embedding=None,
        embedding_name=None,
        knowledge_index=None,
    ):
        if embed is not None and embedding is not None:
            raise ValueError("Pass either embed or embedding, not both")
        if embedding is not None:
            if isinstance(embedding, Mapping):
                embedding = EmbeddingConfig(**embedding)
            if not isinstance(embedding, EmbeddingConfig):
                raise TypeError("embedding must be an EmbeddingConfig or mapping")
            remote = RemoteEmbedding(embedding)
            embed = remote.embed
            embedding_name = embedding_name or remote.name
        if embed is not None and not callable(embed):
            raise TypeError("embed must be callable")
        self._repository = repository
        self._resolve_secret = resolve_secret
        self._embed = embed
        self._embedding_name = (embedding_name or _embedding_identity(embed)) if embed is not None else None
        self._knowledge_index = knowledge_index
        self._allowed = frozenset(allowed) if allowed is not None else _INDEX.keys()

    @classmethod
    def from_env(cls, **kwargs):
        if "embed" not in kwargs and "embedding" not in kwargs:
            config = EmbeddingConfig.from_env()
            if config is not None:
                kwargs["embedding"] = config
        if "knowledge_index" not in kwargs:
            index = os.environ.get("PRISM_TOOLS_KNOWLEDGE_INDEX", "").strip()
            if index:
                kwargs["knowledge_index"] = index
        return cls(**kwargs)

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

    def execute(self, name: str, arguments: dict, *, read_bytes: Callable[[str], bytes] | None = None):
        """Return structured data, (extension, bytes), or a list of named artifacts."""
        self.describe(name)
        return execution.execute(
            name,
            arguments,
            read_bytes,
            self._repository,
            self._resolve_secret,
            self._embed,
            self._embedding_name,
            self._knowledge_index,
        )
