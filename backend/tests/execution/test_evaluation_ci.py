import httpx
import pytest

from app.evals.ci import check


@pytest.mark.parametrize(
    "status,gate,failures,expected",
    [
        ("passed", True, [[], ["contains"]], 0),
        ("failed", False, [[], []], 1),
        ("cancelled", False, [], 1),
        ("passed", False, [[], []], 1),
        ("passed", True, [[]], 2),
        ("passed", True, [[], ["execution"]], 2),
        ("passed", True, [["contains"], ["contains"]], 2),
    ],
)
def test_ci_checks_complete_report(status, gate, failures, expected):
    def respond(request):
        if request.url.path == "/suites/s":
            return httpx.Response(200, json={"cases": [{"name": "0"}, {"name": "1"}]})
        if request.method == "POST":
            return httpx.Response(202, json={"id": "j"})
        assert request.url.path == "/jobs/j"
        results = [{"name": str(i), "failures": errors, "runId": str(i)} for i, errors in enumerate(failures)]
        return httpx.Response(
            200,
            json={
                "id": "j",
                "suite_id": "s",
                "agent_id": "a",
                "threshold": 50,
                "status": status,
                "gate": gate,
                "results": results,
            },
        )

    with httpx.Client(base_url="https://example.test", transport=httpx.MockTransport(respond)) as client:
        assert check(client, "s", "a", 50, 30) == expected
