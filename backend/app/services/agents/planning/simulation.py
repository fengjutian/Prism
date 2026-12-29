"""Read-only estimates from a declared plan. No model or tool invocation."""

from app.core.tool_scope import permits
from app.services.agents.collaboration.subagent_quality import classify_subagent_task_risk
from app.services.agents.delivery.task_review import profile
from app.services.agents.tools.risk_gate import risk_class
from app.services.usage_reporting.pricing import current_price_table
from app.services.usage_reporting.quota import estimate_input_tokens


def simulate(agent, body):
    task = profile(body.task)
    calls = body.model_calls or min(12, max(task["steps"], len(body.tools) + 1))
    initial = estimate_input_tokens(
        [{"role": "system", "content": agent.system_prompt or ""}, {"role": "user", "content": body.task}]
    )
    growth = body.output_tokens_per_call + body.tool_tokens_per_call
    prompt = initial * calls + growth * calls * (calls - 1) // 2
    completion = body.output_tokens_per_call * calls
    table = current_price_table()
    amount = table.cost_micros(agent.model, prompt, completion)
    blockers = []
    steps = []
    for tool in body.tools:
        bound = permits(agent, tool)
        steps.append({"tool": tool, "risk": risk_class(tool) or "unclassified", "binding_excluded": not bound})
        if not bound and "tool_not_bound" not in blockers:
            blockers.append("tool_not_bound")
    if body.token_budget and prompt + completion > body.token_budget:
        blockers.append("token_budget")
    if body.cost_budget_micros:
        if amount is None:
            blockers.append("price_unknown")
        elif amount > body.cost_budget_micros:
            blockers.append("cost_budget")
    return {
        "model": agent.model,
        "model_calls": calls,
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "estimated_cost_micros": amount,
        "currency": table.currency,
        "priced": amount is not None,
        "blockers": blockers,
        "task": task,
        "risk": classify_subagent_task_risk(body.task),
        "steps": steps,
        "simulation_only": True,
    }
