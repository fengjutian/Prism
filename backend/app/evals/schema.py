"""评测套件的文件格式。

套件是纯 JSON，便于进版本控制、也便于人读。一个用例 = 一次「发消息 + 断言」。
"""

from __future__ import annotations

from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.evals.evidence_review import EvidenceReview


class Expect(BaseModel):
    """对一次运行的断言。全部满足才算通过。"""

    model_config = ConfigDict(extra="forbid")
    evidence_review: EvidenceReview | None = None
    tool_results: list[tuple[str, str]] | None = None
    # 只断言「产生了错误的工具调用」：(工具名, 错误码)。
    # 与 tool_results 分开是因为二者语义不同：状态 failed 既可能是「参数不合法、根本没执行」，
    # 也可能是「执行了但报错」。只有错误码能区分这两者。
    tool_error_codes: list[tuple[str, str]] | None = None
    reference_answers: list[str] | None = Field(default=None, min_length=1)
    max_cost_usd: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    contains: list[str] = Field(default_factory=list)
    not_contains: list[str] = Field(default_factory=list)
    regex: str | None = None
    run_status: str | None = None
    min_tool_calls: int | None = None
    max_tool_calls: int | None = None
    max_duration_ms: float | None = None
    model_attempts: int | None = Field(default=None, ge=0, strict=True)


class MockToolCall(BaseModel):
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class EvalTool(BaseModel):
    """套件需要的工具定义，跑之前会确保已注册。"""

    name: str
    description: str = ""
    input_schema: dict[str, Any] = Field(default_factory=dict)
    execution_type: str = "builtin"


class EvalCase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    prompt: str
    system_prompt: str = "You are a helpful assistant."

    # 指定 mock_reply 时使用确定性 provider，评测不依赖真实模型，可在 CI 里跑。
    mock_reply: str | None = None
    mock_model_faults: list[Literal["first_response_timeout", "429", "500", "502", "503"]] = Field(
        default_factory=list, max_length=10
    )
    # 指定时先让模型请求一次工具调用，再给出最终回答。
    mock_tool_call: MockToolCall | None = None
    final_reply: str = "已完成"

    # 每个用例独占一个 Agent，可通过策略规则预置授权
    allow_tools: list[str] = Field(default_factory=list)

    usd_per_million: tuple[float, float] | None = None
    expect: Expect = Field(default_factory=Expect)

    @model_validator(mode="after")
    def check_mock_options(self) -> Self:
        uses_mock = self.mock_reply is not None or self.mock_tool_call is not None
        if not uses_mock and (self.mock_model_faults or self.expect.model_attempts is not None):
            raise ValueError("Model faults and attempt assertions require a mock provider")
        return self


class EvalSuite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    tools: list[EvalTool] = Field(default_factory=list)
    cases: list[EvalCase] = Field(min_length=1)
