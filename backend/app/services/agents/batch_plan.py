"""In-process planning only. Existing hard budget accounts remain authoritative."""

from app.core.errors import AppError, ErrorCode


def dependencies(tasks):
    graph = []
    for task in tasks:
        edges = task.get("depends_on", [])
        if not isinstance(edges, list) or any(type(i) is not int or not 0 <= i < len(tasks) for i in edges):
            raise AppError(ErrorCode.VALIDATION_ERROR, "子任务依赖无效或存在循环", status_code=422)
        graph.append(list(dict.fromkeys(edges)))
    remaining = set(range(len(tasks)))
    while remaining:
        ready = {i for i in remaining if remaining.isdisjoint(graph[i])}
        if not ready:
            raise AppError(ErrorCode.VALIDATION_ERROR, "子任务依赖无效或存在循环", status_code=422)
        remaining -= ready
    return graph


class BatchShares:
    """Reserve shares synchronously before dispatch. Release only settled balances."""

    def __init__(self, tasks, arguments, policy):
        self.left = {}
        self.weights = {i: max(1, min(10, int(t.get("budget_weight", 1)))) for i, t in enumerate(tasks)}
        if arguments.get("dynamic_budget"):
            for key in ("token_budget", "cost_budget_micros"):
                caps = [int(source[key]) for source in (arguments, policy) if source.get(key)]
                if caps:
                    self.left[key] = min(caps)
        self.allocations = {}

    def reserve(self, index, task):
        if index in self.allocations:
            return self.allocations[index]
        total = sum(self.weights.values())
        weight = self.weights.pop(index)
        shares = {}
        for key, remaining in self.left.items():
            if remaining <= 0:
                return None
            quota = max(1, remaining * weight // total)
            shares[key] = min(quota, int(task.get(key) or quota))
        for key, value in shares.items():
            self.left[key] -= value
        self.allocations[index] = shares
        return shares

    def settle(self, index, account):
        for key, value in self.allocations[index].items():
            spent = (
                account.consumed_tokens + account.held_tokens
                if key == "token_budget"
                else account.consumed_cost_micros + account.held_cost_micros
            )
            self.left[key] += value - spent
