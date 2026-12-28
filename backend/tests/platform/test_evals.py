"""评测执行器与 CLI。"""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from pydantic import ValidationError

from app.evals.__main__ import main
from app.evals.runner import load_suite, run_case, run_suite
from app.evals.schema import EvalSuite
from app.services.agents.runtime import agent_runtime
from app.services.model_providers.registry import ProviderRegistry

BACKEND_ROOT = Path(__file__).resolve().parents[2]
EVALS_DIR = BACKEND_ROOT / "evals"


def test_mock_cases_skip_catalog_and_restore_context(client, monkeypatch):
    candidates = Mock(side_effect=AssertionError("mock evaluation attempted model routing"))
    monkeypatch.setattr(ProviderRegistry, "candidates", candidates)
    original = agent_runtime.get_model_provider
    report = run_suite(client, load_suite(EVALS_DIR / "reliability.json"))

    candidates.assert_not_called()
    assert report.failed == 0, [result.to_dict() for result in report.results]
    assert agent_runtime.run_provider_override.get() is None
    assert agent_runtime.get_model_provider is original


def test_failed_mock_request_restores_outer_provider():
    outer = Mock()
    client = Mock()
    client.post.side_effect = [
        Mock(json=lambda: {"id": "agent"}),
        Mock(json=lambda: {"id": "conversation"}),
        RuntimeError("request interrupted"),
    ]
    case = load_suite(EVALS_DIR / "reliability.json").cases[-1]
    token = agent_runtime.run_provider_override.set(outer)
    try:
        with pytest.raises(RuntimeError, match="request interrupted"):
            run_case(client, case, suite_name="reliability")
        assert agent_runtime.run_provider_override.get() is outer
    finally:
        agent_runtime.run_provider_override.reset(token)


def test_model_recovery_uses_gateway_retries(client, monkeypatch):
    candidates = Mock(side_effect=AssertionError("unexpected model routing"))
    monkeypatch.setattr(ProviderRegistry, "candidates", candidates)
    suite = load_suite(EVALS_DIR / "model_recovery.json")
    report = run_suite(client, suite)
    candidates.assert_not_called()
    assert report.failed == 0, report.to_dict()
    assert [result.to_dict()["model_attempts"] for result in report.results] == [2] * 5


@pytest.mark.parametrize(
    "options",
    [
        {"mock_model_faults": ["429"]},
        {"expect": {"model_attempts": 1}},
        {"mock_replly": "typo"},
        {"mock_reply": "ok", "mock_model_faults": ["unsupported"]},
    ],
)
def test_invalid_mock_configuration_cannot_select_live_model(options):
    with pytest.raises(ValidationError):
        EvalSuite.model_validate({"name": "invalid", "cases": [{"name": "x", "prompt": "x", **options}]})


def test_wrong_attempt_count_fails_case(client):
    suite = load_suite(EVALS_DIR / "model_recovery.json")
    case = suite.cases[0]
    case.expect.model_attempts = 1
    result = run_case(client, case, suite_name=suite.name)
    assert not result.passed
    assert "Expected 1 model attempts, got 2" in result.failures


def test_load_suite():
    suite = load_suite(EVALS_DIR / "baseline.json")

    assert suite.name == "baseline"
    assert len(suite.cases) == 3
    assert suite.cases[0].expect.contains


def test_baseline_suite_passes(client):
    report = run_suite(client, load_suite(EVALS_DIR / "baseline.json"))

    assert report.failed == 0, [result.to_dict() for result in report.results]
    assert report.passed == 3


def test_tools_suite_passes(client):
    report = run_suite(client, load_suite(EVALS_DIR / "tools.json"))

    assert report.failed == 0, [result.to_dict() for result in report.results]


def test_failed_expectation_is_reported(client):
    suite = EvalSuite.model_validate(
        {
            "name": "failing",
            "cases": [
                {
                    "name": "永远失败",
                    "prompt": "x",
                    "mock_reply": "实际回答",
                    "expect": {"contains": ["不存在的词"]},
                }
            ],
        }
    )

    report = run_suite(client, suite)

    assert report.failed == 1
    assert "不存在的词" in report.results[0].failures[0]


def test_tool_call_expectations_are_checked(client):
    suite = EvalSuite.model_validate(
        {
            "name": "tool-expect",
            "tools": [
                {
                    "name": "echo",
                    "input_schema": {
                        "type": "object",
                        "properties": {"text": {"type": "string"}},
                        "required": ["text"],
                        "additionalProperties": False,
                    },
                }
            ],
            "cases": [
                {
                    "name": "期望有工具调用",
                    "prompt": "hi",
                    "mock_tool_call": {"name": "echo", "arguments": {"text": "hi"}},
                    "final_reply": "done",
                    "expect": {"min_tool_calls": 1},
                }
            ],
        }
    )

    report = run_suite(client, suite)
    assert report.failed == 0, [result.to_dict() for result in report.results]


def test_report_serializes(client):
    report = run_suite(client, load_suite(EVALS_DIR / "baseline.json"))
    payload = report.to_dict()

    json.dumps(payload)  # 必须可 JSON 序列化
    assert payload["total"] == 3
    assert payload["failed"] == 0
    assert payload["results"][0]["run_id"]


def test_cli_returns_zero_on_success():
    assert main(["--suite", str(EVALS_DIR / "baseline.json"), "--quiet"]) == 0


def test_cli_returns_one_on_failure(tmp_path):
    path = tmp_path / "fail.json"
    path.write_text(
        json.dumps(
            {
                "name": "failing",
                "cases": [
                    {
                        "name": "nope",
                        "prompt": "x",
                        "mock_reply": "a",
                        "expect": {"contains": ["zzz"]},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    assert main(["--suite", str(path), "--quiet"]) == 1


def test_cli_writes_json_report(tmp_path):
    report_path = tmp_path / "report.json"

    code = main(
        [
            "--suite",
            str(EVALS_DIR / "baseline.json"),
            "--suite",
            str(EVALS_DIR / "tools.json"),
            "--json",
            str(report_path),
            "--quiet",
        ]
    )

    assert code == 0
    payload = json.loads(report_path.read_text(encoding="utf-8"))
    # 重复传 --suite 必须累积，而不是后者覆盖前者
    assert [entry["suite"] for entry in payload] == ["baseline", "tools"]
    assert all(entry["failed"] == 0 for entry in payload)
