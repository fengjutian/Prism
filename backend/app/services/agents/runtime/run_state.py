from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.models.entities import Agent, Message, Run
from app.services.agents.catalog import agent_releases
from app.services.conversations.context import ContextResult
from app.services.execution.runs import RunRecorder
from app.services.model_providers.model_gateway import ModelReply


@dataclass
class RunState:
    """一次运行的共享状态：流式与非流式走同一套准备与收尾。"""

    # 发布生效时这里装的是发布快照，不是 ORM 对象（见 agent_releases.EffectiveAgent）
    agent: Agent | agent_releases.EffectiveAgent
    run: Run
    recorder: RunRecorder
    user_message: Message
    user_created_at: datetime
    run_id: str
    fallback: dict[str, Any]
    context: ContextResult
    tool_specs: list[dict[str, Any]]
    tool_names: list[str]
    messages: list[dict[str, Any]]
    # 从检查点续跑时的起始轮次（新运行为 1）
    start_iteration: int = 1
    # 本次运行收到的执行器日志字符数（增量文本不落库，只留汇总）
    log_chars: int = 0
    # 模型上报的 token 合计。None = 模型没上报（**不是** 0）。
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    # 有没有哪一轮模型没上报 token——有一轮缺，这次运行的合计就不可信。
    tokens_complete: bool = True
    # system 提示词的构成（agent / skills / mode / memory / summary 的字符数），
    # 用于回答「system 里的空间被谁吃了」。续跑时拿不到原始拼装过程，
    # 留空——分解里 system_parts_known 会标 False。
    context_parts: dict[str, int] = field(default_factory=dict)
    # 实际服务这次运行的上游（AI 网关写回）。空表示还没调过模型。
    provider_id: str = ""
    # token 来源：reported（模型上报）/ reserved（没上报，按预留额记账）。
    usage_source: str = ""
    # 预估消耗的 token 合计。模型没上报时用它做运行预算判断——
    # 宁可早停（保险丝），也不要让一次死循环烧穿账户。
    estimated_tokens: int = 0
    # 原始用户输入（可能已被 input guardrail 脱敏）。
    user_content: str = ""
    has_images: bool = False
    source_links: dict[str, dict] = field(default_factory=dict)
    review_evidence: dict[str, str] = field(default_factory=dict)
    verification: dict[str, Any] | None = None
    tool_receipts: list[dict[str, str]] = field(default_factory=list)
    memory_chars: int = 0
    team_chars: int = 0
    config_hash: str = ""
    # 运行前能力诊断里需要告诉用户的工具权限限制。
    capability_notice: str = ""
    # 渐进式工具加载：只给了「名字 + 一句话」的那批工具的**完整** spec。
    # 空列表 = 没启用（或没超阈值），一次 tool_search 都不会发生。
    deferred_specs: list[dict[str, Any]] = field(default_factory=list)
    # 本次运行收到的全部模型思考增量；最终回答落库时一起保存，只用于展示。
    reasoning_chunks: list[str] = field(default_factory=list)


def accumulate_usage(state: RunState, reply: ModelReply) -> None:
    """把这一轮模型上报的 token 累加到运行状态。

    没有上报就是**缺数据**，不是 0：写 0 会被报表当成「这次真的没消耗」。
    任何一轮没上报，这次运行的 token 合计就不可信 → 标成不完整，
    结束时写 None（而不是一个偏小的数字）。

    `usage_source` 是**粘性**的：只要有一轮是 reserved，整次运行就是 reserved。
    混着记会让「哪些消耗是估的」这个问题没有答案。
    """
    if reply.provider_id:
        state.provider_id = reply.provider_id
    if reply.usage_source:
        if state.usage_source == "reserved" or reply.usage_source == "reserved":
            state.usage_source = "reserved"
        else:
            state.usage_source = reply.usage_source
    if reply.prompt_tokens is None or reply.completion_tokens is None:
        state.tokens_complete = False
        return
    state.prompt_tokens = (state.prompt_tokens or 0) + reply.prompt_tokens
    state.completion_tokens = (state.completion_tokens or 0) + reply.completion_tokens
