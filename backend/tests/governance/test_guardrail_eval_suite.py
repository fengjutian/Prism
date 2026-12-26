"""Guardrail 回归集：读取 ``backend/evals/guardrails.json`` 并断言策略行为。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.core.config import settings
from app.db.session import SessionLocal
from app.services.governance import guardrails

DATA = Path(__file__).resolve().parents[2] / "evals" / "guardrails.json"
SUITES = json.loads(DATA.read_text(encoding="utf-8"))["suites"]


@pytest.mark.parametrize("suite", SUITES, ids=[suite["id"] for suite in SUITES])
def test_guardrail_eval_suite(client, monkeypatch, suite):
    monkeypatch.setattr(settings, "guardrail_enabled", True)
    response = client.post(
        "/api/v1/guardrails/policies",
        json={
            "name": f"eval-{suite['id']}",
            "direction": suite["direction"],
            "action": suite["action"],
            "rules": guardrails.PRESET_RULES[suite["preset"]],
        },
    )
    assert response.status_code == 201, response.text
    with SessionLocal() as db:
        for case in suite["cases"]:
            result = guardrails.check(db, case["text"], suite["direction"])
            assert result.action == case["expect"], (
                f"{suite['id']}: {case['text']!r} -> {result.action}, expected {case['expect']}"
            )
            db.rollback()
