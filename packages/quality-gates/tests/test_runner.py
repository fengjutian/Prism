from __future__ import annotations

import json
from pathlib import Path

import pytest

from oaos_quality_gates import Gate, GateRunner, write_json_report


def test_gate_validates_required_fields(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="name"):
        Gate("", ["python"], tmp_path)
    with pytest.raises(ValueError, match="command"):
        Gate("empty", [], tmp_path)


def test_runner_continues_after_failure_and_merges_environment(tmp_path: Path) -> None:
    observed: list[tuple[str, dict[str, str]]] = []
    returncodes = {"first": 2, "second": 0}

    def execute(gate: Gate, env: dict[str, str]) -> int:
        observed.append((gate.name, dict(env)))
        return returncodes[gate.name]

    ticks = iter((1.0, 2.5, 10.0, 10.25))
    gates = [
        Gate("first", ["one"], tmp_path, env={"SHARED": "gate"}),
        Gate("second", ["two"], tmp_path),
    ]
    summary = GateRunner(executor=execute, clock=lambda: next(ticks)).run(gates, base_env={"SHARED": "base"})

    assert [result.returncode for result in summary.results] == [2, 0]
    assert [result.elapsed_seconds for result in summary.results] == [1.5, 0.25]
    assert [name for name, _ in observed] == ["first", "second"]
    assert observed[0][1]["SHARED"] == "gate"
    assert observed[1][1]["SHARED"] == "base"
    assert summary.exit_code == 1


def test_json_report_has_stable_schema(tmp_path: Path) -> None:
    gate = Gate("ok", ["python", "-V"], tmp_path)
    summary = GateRunner(executor=lambda _gate, _env: 0, clock=iter((3.0, 3.5)).__next__).run([gate])
    report = tmp_path / "reports" / "quality.json"

    write_json_report(summary, report)

    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["schema_version"] == 1
    assert payload["passed"] is True
    assert payload["failed"] == 0
    assert payload["results"][0]["elapsed_seconds"] == 0.5


def test_missing_executable_becomes_failed_result(tmp_path: Path) -> None:
    def missing(_gate: Gate, _env: dict[str, str]) -> int:
        raise FileNotFoundError("missing-tool")

    summary = GateRunner(executor=missing, clock=iter((1.0, 1.1)).__next__).run(
        [Gate("missing", ["missing-tool"], tmp_path)]
    )

    assert summary.exit_code == 1
    assert summary.results[0].returncode == 127
    assert summary.results[0].error == "missing-tool"
