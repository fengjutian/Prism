import pytest

from app.core.config import settings
from app.core.errors import AppError
from app.services.usage_reporting.hard_budget import (
    BudgetAccount,
    account_snapshot,
    budget_scope,
    reserve_hard_budget,
)


def test_hierarchical_budget_reserves_before_model_call(monkeypatch):
    monkeypatch.setattr(settings, "redis_url", "")
    team = BudgetAccount("team", "team-1", token_limit=100)
    task = BudgetAccount("task", "task-1", token_limit=60)

    with budget_scope([team, task]):
        held = reserve_hard_budget(model="test", input_tokens=20, output_tokens=30)
        assert held is not None
        with pytest.raises(AppError) as error:
            reserve_hard_budget(model="test", input_tokens=10, output_tokens=10)

    assert error.value.status_code == 429
    held.settle(actual_tokens=40, actual_cost_micros=0)
    assert account_snapshot(team)["consumed_tokens"] == 40
    assert account_snapshot(task)["held_tokens"] == 0


def test_cost_budget_fails_closed_without_model_price(monkeypatch):
    monkeypatch.setattr(settings, "redis_url", "")
    monkeypatch.setattr(settings, "model_prices", "")
    account = BudgetAccount("task", "task-2", cost_limit_micros=100)

    with budget_scope([account]), pytest.raises(AppError) as error:
        reserve_hard_budget(model="unpriced", input_tokens=1, output_tokens=1)

    assert error.value.status_code == 429
