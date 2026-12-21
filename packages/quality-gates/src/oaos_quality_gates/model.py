"""Stable data model shared by local checks, CI and report consumers."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Gate:
    """One executable quality gate."""

    name: str
    argv: list[str]
    cwd: Path
    slow: bool = False
    env: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("gate name must not be empty")
        if not self.argv:
            raise ValueError(f"gate {self.name!r} must have a command")


@dataclass(frozen=True, slots=True)
class GateResult:
    """Observed result of one gate execution."""

    name: str
    argv: tuple[str, ...]
    cwd: str
    returncode: int
    elapsed_seconds: float
    error: str | None = None

    @property
    def passed(self) -> bool:
        return self.returncode == 0


@dataclass(frozen=True, slots=True)
class GateSummary:
    """Complete result set for one runner invocation."""

    results: tuple[GateResult, ...]

    @property
    def failed(self) -> tuple[GateResult, ...]:
        return tuple(result for result in self.results if not result.passed)

    @property
    def exit_code(self) -> int:
        return 1 if self.failed else 0
