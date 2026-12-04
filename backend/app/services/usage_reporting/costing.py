"""把一次运行结算成一条计费记录（V0.4）。

调用点只有一个：`RunRecorder.succeed`——运行成功结算时、以及人工审批续跑
再次结算时都会经过它。放在这里而不是接口层，是因为「金额」必须和
「token 数、模型名」在同一次事务里落库，否则报表会出现「有 token 没金额」。

失败（`finalize_failure`）不写计费：失败运行可能只跑了一半，
token 也可能没上报；把半截金额记进账单比不记更糟。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.entities import Run, RunCost
from app.services.usage_reporting.pricing import PriceTable, current_price_table


def record_run_cost(
    db: Session, run: Run, *, table: PriceTable | None = None
) -> RunCost | None:
    """按运行上已结算的 token 写（或更新）一条 `RunCost`。

    返回 `None` 表示这次运行连 token 都没有，无法计费。
    """
    if run.prompt_tokens is None and run.completion_tokens is None:
        return None

    table = table or current_price_table()
    prompt_tokens = max(0, run.prompt_tokens or 0)
    completion_tokens = max(0, run.completion_tokens or 0)

    record = db.scalar(select(RunCost).where(RunCost.run_id == run.id))
    if record is None:
        record = RunCost(run_id=run.id)
        db.add(record)

    record.agent_id = run.agent_id
    record.model = run.model
    record.prompt_tokens = prompt_tokens
    record.completion_tokens = completion_tokens
    record.currency = table.currency

    price = table.price_for(run.model)
    if price is None:
        # 价格表里没有这个模型：留痕但不算钱。金额为 0 且 priced=False，
        # 报表据此把「没算钱」与「真的 0 元」区分开。
        record.priced = False
        record.input_price_micros = 0
        record.output_price_micros = 0
        record.input_cost_micros = 0
        record.output_cost_micros = 0
        record.total_cost_micros = 0
        return record

    record.priced = True
    # 单价以「每百万 token 的微单位」存快照，便于调价后回看当时的口径。
    record.input_price_micros = price.cost_micros(1_000_000, 0)
    record.output_price_micros = price.cost_micros(0, 1_000_000)
    record.input_cost_micros = price.cost_micros(prompt_tokens, 0)
    record.output_cost_micros = price.cost_micros(0, completion_tokens)
    record.total_cost_micros = record.input_cost_micros + record.output_cost_micros
    return record
