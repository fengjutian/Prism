"""Provider protocol adaptation for the platform's canonical model messages.

The rest of the application uses stable, human-readable tool identifiers such
as ``local_directory.create``.  Upstream protocols are allowed to impose
stricter wire constraints; adapters translate at the boundary and restore the
canonical identifiers before a reply reaches the agent harness.
"""

from __future__ import annotations

import copy
import hashlib
import re
from dataclasses import dataclass
from typing import Any


_OPENAI_TOOL_NAME = re.compile(r"^[A-Za-z0-9_-]+$")


@dataclass(frozen=True)
class ProtocolCapabilities:
    """Wire-level constraints for one provider protocol."""

    tool_name_pattern: re.Pattern[str] = _OPENAI_TOOL_NAME
    max_tool_name_length: int = 128


@dataclass(frozen=True)
class AdaptedRequest:
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]] | None
    upstream_to_canonical: dict[str, str]

    def restore_tool_name(self, name: str) -> str:
        return self.upstream_to_canonical.get(name, name)


class ModelProtocolAdapter:
    """Translate canonical requests to a provider-safe wire representation."""

    _ALIAS_PREFIX = "oaos_"

    def __init__(self, capabilities: ProtocolCapabilities | None = None) -> None:
        self.capabilities = capabilities or ProtocolCapabilities()

    def adapt(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> AdaptedRequest:
        canonical_names = self._collect_tool_names(messages, tools)
        canonical_to_upstream, upstream_to_canonical = self._build_name_maps(canonical_names)
        return AdaptedRequest(
            messages=self._rewrite_message_names(messages, canonical_to_upstream),
            tools=self._rewrite_tool_names(tools, canonical_to_upstream),
            upstream_to_canonical=upstream_to_canonical,
        )

    @staticmethod
    def _collect_tool_names(
        messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None
    ) -> set[str]:
        names: set[str] = set()
        for tool in tools or []:
            function = tool.get("function")
            if isinstance(function, dict) and isinstance(function.get("name"), str):
                names.add(function["name"])
        for message in messages:
            for call in message.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                function = call.get("function")
                if isinstance(function, dict) and isinstance(function.get("name"), str):
                    names.add(function["name"])
        return names

    def _build_name_maps(self, names: set[str]) -> tuple[dict[str, str], dict[str, str]]:
        canonical_to_upstream: dict[str, str] = {}
        upstream_to_canonical: dict[str, str] = {}

        # Reserve already-valid names first so a generated alias can never
        # shadow an application's real tool identifier.
        for name in sorted(names):
            if self._is_valid(name):
                canonical_to_upstream[name] = name
                upstream_to_canonical[name] = name

        for name in sorted(names):
            if name in canonical_to_upstream:
                continue
            salt = 0
            while True:
                source = name if salt == 0 else f"{name}:{salt}"
                digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
                alias = f"{self._ALIAS_PREFIX}{digest}"
                if alias not in upstream_to_canonical:
                    break
                salt += 1
            canonical_to_upstream[name] = alias
            upstream_to_canonical[alias] = name

        return canonical_to_upstream, upstream_to_canonical

    def _is_valid(self, name: str) -> bool:
        return (
            bool(name)
            and len(name) <= self.capabilities.max_tool_name_length
            and self.capabilities.tool_name_pattern.fullmatch(name) is not None
        )

    @staticmethod
    def _rewrite_message_names(
        messages: list[dict[str, Any]], name_map: dict[str, str]
    ) -> list[dict[str, Any]]:
        rewritten = copy.deepcopy(messages)
        for message in rewritten:
            for call in message.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                function = call.get("function")
                if not isinstance(function, dict):
                    continue
                name = function.get("name")
                if isinstance(name, str):
                    function["name"] = name_map.get(name, name)
        return rewritten

    @staticmethod
    def _rewrite_tool_names(
        tools: list[dict[str, Any]] | None, name_map: dict[str, str]
    ) -> list[dict[str, Any]] | None:
        if tools is None:
            return None
        rewritten = copy.deepcopy(tools)
        for tool in rewritten:
            function = tool.get("function")
            if not isinstance(function, dict):
                continue
            name = function.get("name")
            if isinstance(name, str):
                function["name"] = name_map.get(name, name)
        return rewritten


OPENAI_COMPATIBLE_ADAPTER = ModelProtocolAdapter()

