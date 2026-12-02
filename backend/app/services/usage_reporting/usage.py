"""用量报表：按时间桶与维度聚合运行与工具调用。

**为什么在 Python 里聚合，而不是 SQL `GROUP BY`**：时间分桶在 SQLite 与 PostgreSQL
上用的函数不同（`date` / `date_trunc`），时区处理也不一致；放在 Python 里两端行为
一样，也才做得成「没有数据的那天也要出现在折线图上」这种展示逻辑。
窗口内只取需要的几列，不加载整行实体。

**token 口径**：模型网关会解析 `usage`（见 `model_providers/model_gateway.py`），
所以这里能给出 token 合计。但**模型没上报就是缺数据，不是 0**——
因此 token 合计一定配两个字段：`runs_with_usage`（上报过多少次运行）与
`usage_coverage`（占比）。覆盖不满 100% 时，token 合计是**下界**。

**金额还没做**：token 数是它的前置，剩下的是一张模型价格表。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.tenancy import INCLUDE_ALL_TENANTS
from app.models.entities import Agent, Run, RunCost, Tenant, ToolInvocation

logger = logging.getLogger(__name__)

# 时间桶粒度与分解维度
BUCKETS = ("day", "week", "month")
# provider 是 AI 网关引入的维度：同一个逻辑模型可能由不同的实际上游服务，
# 换路由之后要能看出「这次消耗是哪个上游吃掉的」。
DIMENSIONS = ("agent", "model", "tool", "provider")

# 窗口上限：再长就没人在界面上看了，而且要扫的行也太多
MAX_DAYS = 366


@dataclass
class UsageBucket:
    """一段时间或一个维度上的用量汇总。"""

    key: str
    runs: int = 0
    succeeded: int = 0
    failed: int = 0
    running: int = 0
    tool_calls: int = 0
    prompt_chars: int = 0
    answer_chars: int = 0
    errors: int = 0
    duration_total_ms: int = 0
    duration_count: int = 0
    # 模型上报的 token 合计；只有上报过的运行才计入
    prompt_tokens: int = 0
    completion_tokens: int = 0
    # 上报了 token 的运行数——它是 token 合计的**覆盖范围**。
    # 没有这个对照项，用户会把"部分运行没上报"看成"消耗就这么少"。
    runs_with_usage: int = 0
    # 金额（微单位，1e-6 币种单位）。只有「token 已上报 + 价格表里有这个模型」
    # 的运行才计入，所以它同样带一个覆盖数。
    cost_micros: int = 0
    runs_with_cost: int = 0

    @property
    def avg_duration_ms(self) -> int:
        if not self.duration_count:
            return 0
        return self.duration_total_ms // self.duration_count

    @property
    def usage_coverage(self) -> float:
        """上报了 token 的运行占比（0~1）。runs 为 0 时返回 0。"""
        if not self.runs:
            return 0.0
        return self.runs_with_usage / self.runs

    @property
    def cost_coverage(self) -> float:
        """金额覆盖了「已上报 token 的运行」的比例（0~1）。

        分母刻意是 `runs_with_usage` 而不是 `runs`：token 都没上报的运行，
        再好的价格表也算不出钱来，把它算进分母只会让覆盖率无谓变低。
        """
        if not self.runs_with_usage:
            return 0.0
        return self.runs_with_cost / self.runs_with_usage

    @property
    def cost_amount(self) -> float:
        """金额的十进制值（币种单位），给 xlsx / 图表用；内部仍以微单位为口径。"""
        return self.cost_micros / 1_000_000


@dataclass
class ToolStat:
    """单个工具的调用情况。"""

    key: str
    calls: int = 0
    errors: int = 0
    duration_total_ms: int = 0
    duration_count: int = 0
    runs: int = 0


def _as_utc(value: datetime | None) -> datetime | None:
    """SQLite 读出来的是 naive 时间，统一按 UTC 处理再比较。"""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _bucket_key(moment: datetime, bucket: str) -> str:
    if bucket == "day":
        return moment.date().isoformat()
    if bucket == "week":
        monday = moment.date() - timedelta(days=moment.weekday())
        iso = monday.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    return moment.strftime("%Y-%m")


def _bucket_keys(days: int, bucket: str) -> list[str]:
    """列出窗口内所有桶（含没有数据的天），供折线图补零。"""
    now = now_utc()
    start = now - timedelta(days=days)
    keys: list[str] = []

    if bucket == "day":
        cursor = start.date()
        last = now.date()
        while cursor <= last:
            keys.append(cursor.isoformat())
            cursor += timedelta(days=1)
    elif bucket == "week":
        cursor = start.date() - timedelta(days=start.weekday())
        last = now.date() - timedelta(days=now.weekday())
        while cursor <= last:
            iso = cursor.isocalendar()
            keys.append(f"{iso.year}-W{iso.week:02d}")
            cursor += timedelta(days=7)
    else:
        cursor = start.date().replace(day=1)
        last = now.date().replace(day=1)
        while cursor <= last:
            keys.append(cursor.strftime("%Y-%m"))
            cursor = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
    return keys


def _duration_ms(started_at: datetime | None, finished_at: datetime | None) -> int | None:
    start = _as_utc(started_at)
    end = _as_utc(finished_at)
    if start is None or end is None:
        return None
    delta = (end - start).total_seconds()
    if delta < 0:
        return 0
    return int(delta * 1000)


def _collect_runs(db: Session, since: datetime):
    """取窗口内的运行摘要列。列级查询同样受 ORM 租户过滤约束。

    最后一列是 run id：金额在另一张表里，靠它做关联（见 `_cost_lookup`）。
    """
    return db.execute(
        select(
            Run.started_at,
            Run.finished_at,
            Run.status,
            Run.model,
            Run.agent_id,
            Run.tool_calls,
            Run.prompt_chars,
            Run.answer_chars,
            Run.prompt_tokens,
            Run.completion_tokens,
            Run.id,
            # 实际服务这次运行的上游。改路由之前的历史行为空。
            Run.provider_id,
        ).where(Run.started_at >= since)
    ).all()


def _cost_lookup(
    db: Session, run_ids: list[str], *, all_tenants: bool = False
) -> dict[str, tuple[int, bool]]:
    """run_id → (金额微单位, 是否定价成功)。

    单独查一张表、在 Python 里按 run_id 合并，而不是 LEFT JOIN：
    `with_loader_criteria` 对 join 进来的实体是把条件下推到 ON 还是 WHERE
    并不直观，而外连接一旦被下推到 WHERE 就会把「没有计费记录」的运行整行滤掉——
    那会让报表悄悄少掉未计费的运行。显式两次查询没有这个风险。
    """
    lookup: dict[str, tuple[int, bool]] = {}
    for start in range(0, len(run_ids), 900):
        chunk = run_ids[start : start + 900]
        if not chunk:
            continue
        rows = db.execute(
            select(RunCost.run_id, RunCost.total_cost_micros, RunCost.priced)
            .where(RunCost.run_id.in_(chunk))
            .execution_options(**{INCLUDE_ALL_TENANTS: all_tenants})
        ).all()
        for run_id, micros, priced in rows:
            lookup[run_id] = (micros or 0, bool(priced))
    return lookup


def _collect_runs_with_costs(db: Session, since: datetime):
    rows = _collect_runs(db, since)
    lookup = _cost_lookup(db, [row[10] for row in rows if row[10]])
    return rows, lookup


def _collect_tools(db: Session, since: datetime):
    return db.execute(
        select(
            ToolInvocation.tool_name,
            ToolInvocation.run_id,
            ToolInvocation.status,
            ToolInvocation.error_code,
            ToolInvocation.started_at,
            ToolInvocation.finished_at,
        ).where(ToolInvocation.started_at >= since)
    ).all()


def _apply_run(bucket: UsageBucket, row, cost: tuple[int, bool] | None = None) -> None:
    bucket.runs += 1
    status = row[2]
    if status == "succeeded":
        bucket.succeeded += 1
    elif status == "failed":
        bucket.failed += 1
        bucket.errors += 1
    else:
        bucket.running += 1
    bucket.tool_calls += row[5] or 0
    bucket.prompt_chars += row[6] or 0
    bucket.answer_chars += row[7] or 0
    # token：没上报（NULL）的运行不计入合计，但要计入"覆盖范围"的分子之外。
    if row[8] is not None or row[9] is not None:
        bucket.runs_with_usage += 1
        bucket.prompt_tokens += row[8] or 0
        bucket.completion_tokens += row[9] or 0
    duration = _duration_ms(row[0], row[1])
    if duration is not None:
        bucket.duration_total_ms += duration
        bucket.duration_count += 1
    # 金额：只有 priced=True 的记录才计入合计；未定价的运行不进分母也不进分子。
    if cost is not None:
        micros, priced = cost
        if priced:
            bucket.cost_micros += micros
            bucket.runs_with_cost += 1


def overview(db: Session, *, days: int) -> UsageBucket:
    """窗口内的总量指标。

    `tool_calls` 取运行记录上的累计值（与按 Agent / 模型分解的口径一致）；
    按工具分解用的是 `tool_invocations` 表，两者的窗口过滤条件不同
    （运行按开始时间、调用按调用时间），跨窗口边界的运行会让两边差几条。
    """
    since = now_utc() - timedelta(days=days)
    total = UsageBucket(key="total")
    rows, costs = _collect_runs_with_costs(db, since)
    for row in rows:
        _apply_run(total, row, costs.get(row[10]))
    return total


def timeline(db: Session, *, days: int, bucket: str) -> list[UsageBucket]:
    """按时间桶的序列，空桶补零。"""
    since = now_utc() - timedelta(days=days)
    buckets = {key: UsageBucket(key=key) for key in _bucket_keys(days, bucket)}
    rows, costs = _collect_runs_with_costs(db, since)
    for row in rows:
        started = _as_utc(row[0])
        if started is None:
            continue
        key = _bucket_key(started, bucket)
        target = buckets.get(key)
        if target is None:
            # 窗口边界上可能落在列表之外（按本地日历切桶），忽略即可
            continue
        _apply_run(target, row, costs.get(row[10]))
    return list(buckets.values())


def breakdown(db: Session, *, days: int, dimension: str) -> list[UsageBucket]:
    """按 Agent / 模型 / 工具分解。

    各维度的口径不完全一样，接口文档里写明了：
    - `agent` / `model`：runs 与字符数来自运行记录，tool_calls 取运行上累计的值；
    - `tool`：runs 是「用过该工具的运行数」，tool_calls 是该工具的调用次数，
      字符数不适用（工具调用本身不产生 prompt/answer）。
    """
    since = now_utc() - timedelta(days=days)

    if dimension == "tool":
        return _breakdown_by_tool(db, since)
    return _breakdown_by_runs(db, since, dimension)


def _breakdown_by_runs(db: Session, since: datetime, dimension: str) -> list[UsageBucket]:
    buckets: dict[str, UsageBucket] = {}
    rows, costs = _collect_runs_with_costs(db, since)
    for row in rows:
        if dimension == "agent":
            raw = row[4]
            fallback = "(未指定 Agent)"
        elif dimension == "provider":
            # 改路由之前的历史运行没有上游记录——显示成「未知上游」，
            # **不能**混进某个真实 provider 的分解里（那会让它看起来服务过这些运行）。
            raw = row[11]
            fallback = "(未知上游)"
        else:
            raw = row[3]
            fallback = "(未知模型)"
        key = raw or fallback
        bucket = buckets.setdefault(key, UsageBucket(key=key))
        _apply_run(bucket, row, costs.get(row[10]))
    return sorted(buckets.values(), key=lambda item: item.runs, reverse=True)


def _breakdown_by_tool(db: Session, since: datetime) -> list[UsageBucket]:
    stats: dict[str, ToolStat] = {}
    runs_by_tool: dict[str, set[str]] = {}
    for row in _collect_tools(db, since):
        name = row[0] or "(未命名工具)"
        stat = stats.setdefault(name, ToolStat(key=name))
        stat.calls += 1
        runs_by_tool.setdefault(name, set()).add(row[1] or "")
        if row[2] == "failed" or row[3]:
            stat.errors += 1
        duration = _duration_ms(row[4], row[5])
        if duration is not None:
            stat.duration_total_ms += duration
            stat.duration_count += 1

    buckets: list[UsageBucket] = []
    for name, stat in stats.items():
        bucket = UsageBucket(key=name)
        bucket.tool_calls = stat.calls
        bucket.errors = stat.errors
        bucket.runs = len(runs_by_tool.get(name, ()))
        bucket.duration_total_ms = stat.duration_total_ms
        bucket.duration_count = stat.duration_count
        buckets.append(bucket)
    return sorted(buckets, key=lambda item: item.tool_calls, reverse=True)


def agent_labels(db: Session, agent_ids: set[str]) -> dict[str, str]:
    """Agent id → 名称，给前端展示用。"""
    if not agent_ids:
        return {}
    rows = db.execute(
        select(Agent.id, Agent.name).where(Agent.id.in_(agent_ids))
    ).all()
    return {row[0]: row[1] for row in rows}


def active_dimensions(db: Session, *, days: int) -> tuple[int, int, int]:
    """窗口内用到的 Agent 数、模型数、工具数。"""
    since = now_utc() - timedelta(days=days)
    agents = (
        db.scalar(
            select(func.count(func.distinct(Run.agent_id))).where(
                Run.started_at >= since
            )
        )
        or 0
    )
    models = (
        db.scalar(
            select(func.count(func.distinct(Run.model))).where(Run.started_at >= since)
        )
        or 0
    )
    tools = (
        db.scalar(
            select(func.count(func.distinct(ToolInvocation.tool_name))).where(
                ToolInvocation.started_at >= since
            )
        )
        or 0
    )
    return int(agents), int(models), int(tools)


def platform_breakdown(db: Session, *, days: int) -> list[UsageBucket]:
    """跨租户的用量与成本汇总（平台超管专用）。

    这是**唯一**读全局运行数据的报表函数，因此显式 `include_all_tenants`：
    普通报表依赖 ORM 的租户过滤，这里必须绕开它，绕开的行为要留在代码里可见。
    """
    since = now_utc() - timedelta(days=days)
    rows = db.execute(
        select(
            Run.tenant_id,
            Run.started_at,
            Run.finished_at,
            Run.status,
            Run.model,
            Run.agent_id,
            Run.tool_calls,
            Run.prompt_chars,
            Run.answer_chars,
            Run.prompt_tokens,
            Run.completion_tokens,
            Run.id,
        )
        .where(Run.started_at >= since)
        .execution_options(**{INCLUDE_ALL_TENANTS: True})
    ).all()

    lookup = _cost_lookup(db, [row[11] for row in rows if row[11]], all_tenants=True)
    buckets: dict[str, UsageBucket] = {}
    for row in rows:
        bucket = buckets.setdefault(row[0], UsageBucket(key=row[0]))
        # 复用 _apply_run：列的顺序与租户内报表保持一致，只多了开头的 tenant_id
        _apply_run(bucket, tuple(row)[1:], lookup.get(row[11]))
    return sorted(buckets.values(), key=lambda item: item.cost_micros, reverse=True)


def tenant_names(db: Session, tenant_ids: set[str]) -> dict[str, str]:
    """租户 id → 名称。Tenant 不是租户作用域表，不需要绕过过滤。"""
    if not tenant_ids:
        return {}
    rows = db.execute(
        select(Tenant.id, Tenant.name).where(Tenant.id.in_(tenant_ids))
    ).all()
    return {row[0]: row[1] for row in rows}


def now_utc() -> datetime:
    return datetime.now(UTC)
