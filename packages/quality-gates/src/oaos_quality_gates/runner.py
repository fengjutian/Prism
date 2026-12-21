"""Sequential gate runner with injectable process and clock boundaries."""

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Callable, Iterable, Mapping

from .model import Gate, GateResult, GateSummary

Executor = Callable[[Gate, Mapping[str, str]], int]
Clock = Callable[[], float]


def _subprocess_executor(gate: Gate, env: Mapping[str, str]) -> int:
    completed = subprocess.run(gate.argv, cwd=gate.cwd, check=False, env=dict(env))
    return completed.returncode


class GateRunner:
    """Run all supplied gates and retain every result, even after failures."""

    def __init__(self, executor: Executor = _subprocess_executor, clock: Clock = time.monotonic) -> None:
        self._executor = executor
        self._clock = clock

    def run(
        self,
        gates: Iterable[Gate],
        *,
        base_env: Mapping[str, str] | None = None,
        on_result: Callable[[GateResult], None] | None = None,
    ) -> GateSummary:
        environment = dict(os.environ if base_env is None else base_env)
        results: list[GateResult] = []
        for gate in gates:
            gate_env = dict(environment)
            gate_env.update(gate.env)
            started = self._clock()
            error: str | None = None
            try:
                returncode = self._executor(gate, gate_env)
            except OSError as exc:
                returncode = 127
                error = str(exc)
            elapsed = max(0.0, self._clock() - started)
            result = GateResult(
                name=gate.name,
                argv=tuple(gate.argv),
                cwd=str(gate.cwd),
                returncode=returncode,
                elapsed_seconds=elapsed,
                error=error,
            )
            results.append(result)
            if on_result is not None:
                on_result(result)
        return GateSummary(tuple(results))
