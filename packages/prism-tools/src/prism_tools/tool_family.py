"""Shared namespace defaults used by builtin tool catalogs."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ToolFamily:
    category: str
    kit: str
    keywords: str
