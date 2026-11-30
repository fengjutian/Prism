"""把用量报表导出成 xlsx。

**为什么不直接在路由里拼**：导出要复算五个聚合（总量 / 时间序列 / 三个维度），
每一处口径都要跟 `services/usage.py` 对齐。放在服务层能单独测，
路由只负责鉴权与拼响应头。

**导出的口径必须和屏幕上一致**，否则用户会拿 Excel 里的数去对界面、对不上，
然后怀疑报表是错的。所以这里的每一列都直接取 `usage` 服务算出来的值，
不另起一套统计逻辑。

**token 的两个坑**（这一段是导出功能最容易做错的地方）：
1. 屏幕上有「token 合计」，也有「上报覆盖率」。只导合计会让人以为
   「窗口内总共就用了这些 token」，而实际上没上报的运行根本没算进去。
   所以两列必须**一起**导出。
2. 一个运行都没上报 token 时，合计写成 0 会被读成「消耗为零」。
   这种情况下合计单元格**留空**（空值在 Excel 里不会被 SUM 计入），
   配合覆盖率 0% 才不会误读。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.services import usage
from app.services.usage import UsageBucket
from app.services.xlsx_writer import Sheet

# 每个维度一张表：不同维度的列含义不一样，合成一张会让部分列没有意义
# （工具维度没有 prompt/answer 字符数）。
_BREAKDOWN_SHEETS: tuple[tuple[str, str], ...] = (
    ("agent", "Agent 分解"),
    ("model", "模型分解"),
    ("tool", "工具分解"),
)


def _token_cells(bucket: UsageBucket) -> tuple[Any, Any]:
    """token 合计。没有运行上报过 token 时返回空值，而不是 0。"""
    if not bucket.runs_with_usage:
        return None, None
    return bucket.prompt_tokens, bucket.completion_tokens


def _coverage_percent(bucket: UsageBucket) -> float:
    return round(bucket.usage_coverage * 100, 2)


def _common_columns(bucket: UsageBucket) -> list[Any]:
    """Agent / 模型维度共用的列。工具维度不用它——那两列对工具没有意义。"""
    prompt_tokens, completion_tokens = _token_cells(bucket)
    return [
        bucket.runs,
        bucket.succeeded,
        bucket.failed,
        bucket.tool_calls,
        bucket.prompt_chars,
        bucket.answer_chars,
        bucket.avg_duration_ms,
        prompt_tokens,
        completion_tokens,
        bucket.runs_with_usage,
        _coverage_percent(bucket),
    ]


def _overview_sheet(
    db: Session,
    *,
    days: int,
    generated_at: datetime,
) -> Sheet:
    total = usage.overview(db, days=days)
    agents, models, tools = usage.active_dimensions(db, days=days)
    prompt_tokens, completion_tokens = _token_cells(total)

    rows: list[list[Any]] = [
        ["指标", "值"],
        ["统计窗口(天)", days],
        ["生成时间(UTC)", generated_at.strftime("%Y-%m-%d %H:%M:%S")],
        ["运行总数", total.runs],
        ["成功", total.succeeded],
        ["失败", total.failed],
        ["运行中", total.running],
        ["工具调用总数", total.tool_calls],
        ["prompt 字符数", total.prompt_chars],
        ["answer 字符数", total.answer_chars],
        ["错误数", total.errors],
        ["平均耗时(ms)", total.avg_duration_ms],
        ["prompt token(仅已上报)", prompt_tokens],
        ["completion token(仅已上报)", completion_tokens],
        ["上报了 token 的运行数", total.runs_with_usage],
        ["token 上报覆盖率(%)", _coverage_percent(total)],
        ["用到的 Agent 数", agents],
        ["用到的模型数", models],
        ["用到的工具数", tools],
        ["每日运行配额", settings.daily_run_quota],
    ]
    return Sheet("概览", rows)


def _timeline_sheet(db: Session, *, days: int) -> Sheet:
    buckets = usage.timeline(db, days=days, bucket="day")
    rows: list[list[Any]] = [
        [
            "日期",
            "运行数",
            "成功",
            "失败",
            "运行中",
            "工具调用",
            "prompt 字符",
            "answer 字符",
            "平均耗时(ms)",
            "prompt token(仅已上报)",
            "completion token(仅已上报)",
            "上报 token 的运行数",
            "token 上报覆盖率(%)",
        ]
    ]
    for bucket in buckets:
        prompt_tokens, completion_tokens = _token_cells(bucket)
        rows.append(
            [
                bucket.key,
                bucket.runs,
                bucket.succeeded,
                bucket.failed,
                bucket.running,
                bucket.tool_calls,
                bucket.prompt_chars,
                bucket.answer_chars,
                bucket.avg_duration_ms,
                prompt_tokens,
                completion_tokens,
                bucket.runs_with_usage,
                _coverage_percent(bucket),
            ]
        )
    return Sheet("时间序列", rows)


def _breakdown_sheet(db: Session, *, days: int, dimension: str, title: str) -> Sheet:
    items = usage.breakdown(db, days=days, dimension=dimension)

    if dimension == "agent":
        ids = {item.key for item in items if not item.key.startswith("(")}
        labels = usage.agent_labels(db, ids)
        header = ["Agent ID", "Agent 名称"]
    else:
        labels = {}
        header = ["名称"]

    if dimension == "tool":
        # 工具维度没有字符数与 token：工具调用本身不产生 prompt/answer
        header += ["调用次数", "用到它的运行数", "错误数", "平均耗时(ms)"]
        rows = [header]
        for item in items:
            rows.append(
                [
                    item.key,
                    item.tool_calls,
                    item.runs,
                    item.errors,
                    item.avg_duration_ms,
                ]
            )
        return Sheet(title, rows)

    header += [
        "运行数",
        "成功",
        "失败",
        "工具调用",
        "prompt 字符",
        "answer 字符",
        "平均耗时(ms)",
        "prompt token(仅已上报)",
        "completion token(仅已上报)",
        "上报 token 的运行数",
        "token 上报覆盖率(%)",
    ]
    rows = [header]
    for item in items:
        label = labels.get(item.key, item.key)
        prefix = [item.key, label] if dimension == "agent" else [label]
        rows.append(prefix + _common_columns(item))
    return Sheet(title, rows)


def build_sheets(db: Session, *, days: int, generated_at: datetime) -> list[Sheet]:
    """导出用的全部工作表。"""
    sheets = [
        _overview_sheet(db, days=days, generated_at=generated_at),
        _timeline_sheet(db, days=days),
    ]
    for dimension, title in _BREAKDOWN_SHEETS:
        sheets.append(_breakdown_sheet(db, days=days, dimension=dimension, title=title))
    return sheets
