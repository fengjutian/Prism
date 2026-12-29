"""评测执行器。

被测对象是**平台本身**：鉴权、上下文拼装、工具治理、错误映射、运行记录。
用例可以指定 `mock_reply` / `mock_tool_call` 使用确定性 provider，
这样 CI 里跑不会因模型随机性抖动；不指定时就走配置里的真实模型。

跑法：

    python -m app.evals --suite evals/baseline.json
    python -m app.evals --suite evals/tools.json --json report.json

退出码：全部通过 0，有失败 1（可直接用于 CI）。
"""

from __future__ import annotations

import asyncio
import json
import math
import re
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.evals import eval_agent_name
from app.evals.evidence_review import review_answer
from app.evals.faults import Fault, FaultPlan
from app.evals.schema import EvalCase, EvalSuite
from app.services.agents.runtime import agent_runtime
from app.services.model_providers.model_gateway import ModelProvider, ModelReply, StreamDone, ToolCall


class _StaticProvider(ModelProvider):
    def __init__(self, text: str) -> None:
        self._text = text

    async def stream(self, *, model, messages, tools=None):
        yield StreamDone(reply=ModelReply(text=self._text))


class _ToolCallThenReplyProvider(ModelProvider):
    """第一次请求工具，第二次给出最终回答。"""

    def __init__(self, call: ToolCall, final: str) -> None:
        self._call = call
        self._final = final
        self._first = True

    async def stream(self, *, model, messages, tools=None):
        if self._first:
            self._first = False
            yield StreamDone(reply=ModelReply(text="", tool_calls=(self._call,)))
            return
        yield StreamDone(reply=ModelReply(text=self._final))


class _ScriptedProvider(ModelProvider):
    """Fail before the first token. Only the real gateway decides when to retry."""

    def __init__(self, delegate: ModelProvider, faults: Sequence[str]) -> None:
        self.delegate = delegate
        self.faults = faults
        self.plan = FaultPlan(
            [
                Fault.model_validate({"target": "model", "attempt": index, "kind": fault})
                for index, fault in enumerate(faults, start=1)
            ]
        )

    @property
    def attempts(self) -> int:
        return self.plan.attempts["model"]

    async def stream(self, *, model, messages, tools=None):
        self.plan.hit("model")
        async for event in self.delegate.stream(model=model, messages=messages, tools=tools):
            yield event


@dataclass
class CaseResult:
    name: str
    passed: bool
    duration_ms: float
    failures: list[str] = field(default_factory=list)
    answer: str = ""
    run_id: str | None = None
    tool_correct: bool | None = None
    unsupported_answer: bool | None = None
    cost_usd: float | None = None
    latency_ms: float | None = None
    completed: bool = False
    evidence_verdicts: list[dict[str, Any]] | None = None
    model_attempts: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "passed": self.passed,
            "duration_ms": round(self.duration_ms, 1),
            "failures": self.failures,
            "answer": self.answer,
            "run_id": self.run_id,
            "tool_correct": self.tool_correct,
            "unsupported_answer": self.unsupported_answer,
            "cost_usd": self.cost_usd,
            "latency_ms": self.latency_ms,
            "completed": self.completed,
            "evidence_verdicts": self.evidence_verdicts,
            "model_attempts": self.model_attempts,
        }


@dataclass
class SuiteReport:
    suite: str
    results: list[CaseResult] = field(default_factory=list)
    duration_ms: float = 0.0

    @property
    def passed(self) -> int:
        return sum(1 for result in self.results if result.passed)

    @property
    def failed(self) -> int:
        return len(self.results) - self.passed

    def to_dict(self) -> dict[str, Any]:
        claims = [v["verdict"] for result in self.results for v in (result.evidence_verdicts or [])]
        tools = [r.tool_correct for r in self.results if r.tool_correct is not None]
        unsupported = [r.unsupported_answer for r in self.results if r.unsupported_answer is not None]
        costs = [r.cost_usd for r in self.results if r.cost_usd is not None]
        delays = sorted(r.latency_ms for r in self.results if r.latency_ms is not None)
        return {
            "claim_samples": len(claims),
            "hallucination_rate": sum(v in {"contradicted", "unsupported"} for v in claims) / len(claims)
            if claims
            else None,
            "faithfulness": claims.count("supported") / len(claims) if claims else None,
            "unverifiable_claims": claims.count("unverifiable"),
            "task_completion_rate": sum(r.completed for r in self.results) / len(self.results)
            if self.results
            else None,
            "tool_accuracy": sum(tools) / len(tools) if tools else None,
            "tool_samples": len(tools),
            "unsupported_answer_rate": sum(unsupported) / len(unsupported) if unsupported else None,
            "reference_samples": len(unsupported),
            "known_cost_usd": sum(costs) if costs else None,
            "priced_samples": len(costs),
            "p95_latency_ms": delays[math.ceil(0.95 * len(delays)) - 1] if delays else None,
            "suite": self.suite,
            "total": len(self.results),
            "passed": self.passed,
            "failed": self.failed,
            "duration_ms": round(self.duration_ms, 1),
            "results": [result.to_dict() for result in self.results],
        }


def load_suite(path: str | Path) -> EvalSuite:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return EvalSuite.model_validate(payload)


def _provider_for(case: EvalCase) -> ModelProvider | None:
    if case.mock_tool_call is not None:
        return _ToolCallThenReplyProvider(
            ToolCall(
                id="eval_call_1",
                name=case.mock_tool_call.name,
                arguments=case.mock_tool_call.arguments,
            ),
            case.final_reply,
        )
    if case.mock_reply is not None:
        return _StaticProvider(case.mock_reply)
    return None


def _ensure_tools(client, suite: EvalSuite) -> None:
    for tool in suite.tools:
        response = client.post(
            "/api/v1/tools",
            json={
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.input_schema,
                "execution_type": tool.execution_type,
            },
        )
        # 已注册过不算失败（重复跑同一套件）
        if response.status_code not in (201, 409):
            raise RuntimeError(f"注册工具 {tool.name} 失败: {response.status_code} {response.text}")


def _evaluate(case: EvalCase, *, answer: str, run: dict[str, Any], duration_ms: float) -> list[str]:
    failures: list[str] = []
    expect = case.expect

    for needle in expect.contains:
        if needle not in answer:
            failures.append(f"回答中缺少 {needle!r}")
    for needle in expect.not_contains:
        if needle in answer:
            failures.append(f"回答中不应出现 {needle!r}")
    if expect.regex and re.search(expect.regex, answer) is None:
        failures.append(f"回答不匹配正则 {expect.regex!r}")

    if expect.run_status and run.get("status") != expect.run_status:
        failures.append(f"运行状态是 {run.get('status')!r}，期望 {expect.run_status!r}")

    tool_calls = int(run.get("tool_calls", 0))
    if expect.min_tool_calls is not None and tool_calls < expect.min_tool_calls:
        failures.append(f"工具调用 {tool_calls} 次，少于期望的 {expect.min_tool_calls}")
    if expect.max_tool_calls is not None and tool_calls > expect.max_tool_calls:
        failures.append(f"工具调用 {tool_calls} 次，多于期望的 {expect.max_tool_calls}")

    if expect.max_duration_ms is not None and duration_ms > expect.max_duration_ms:
        failures.append(f"耗时 {duration_ms:.0f}ms 超过上限 {expect.max_duration_ms:.0f}ms")

    return failures


def run_case(client, case: EvalCase, *, suite_name: str) -> CaseResult:
    started = time.perf_counter()

    agent = client.post(
        "/api/v1/agents",
        json={
            "source": "eval",
            "name": eval_agent_name(suite_name, case.name),
            "system_prompt": case.system_prompt,
        },
    ).json()
    for tool_name in case.allow_tools:
        client.post(
            "/api/v1/policy-rules",
            json={"agent_id": agent["id"], "tool_name": tool_name, "effect": "allow", "priority": 100},
        )
    conversation = client.post(f"/api/v1/agents/{agent['id']}/conversations", json={"title": case.name}).json()

    # Use the gateway's single-candidate override, including for catalog models.
    delegate = _provider_for(case)
    mock = _ScriptedProvider(delegate, case.mock_model_faults) if delegate is not None else None
    token = agent_runtime.run_provider_override.set(mock)
    try:
        send_started = time.perf_counter()
        response = client.post(
            f"/api/v1/conversations/{conversation['id']}/messages",
            json={"content": case.prompt},
        )
        send_duration_ms = (time.perf_counter() - send_started) * 1000
    finally:
        agent_runtime.run_provider_override.reset(token)

    duration_ms = (time.perf_counter() - started) * 1000

    attempts = mock.attempts if mock is not None else None
    if response.status_code != 200:
        return CaseResult(
            name=case.name,
            model_attempts=attempts,
            passed=False,
            duration_ms=duration_ms,
            failures=[f"请求失败: {response.status_code} {response.text[:200]}"],
        )

    body = response.json()
    answer = body["assistant_message"]["content"]
    run = client.get(f"/api/v1/runs/{body['run_id']}").json()
    failures = _evaluate(case, answer=answer, run=run, duration_ms=send_duration_ms)
    if case.expect.model_attempts is not None and attempts != case.expect.model_attempts:
        failures.append(f"Expected {case.expect.model_attempts} model attempts, got {attempts}")
    if mock is not None and mock.attempts < len(mock.faults):
        failures.append("Not all scripted model faults were triggered")
    if "status" not in run:
        failures.append("Missing run details")
    correct = None
    if case.expect.tool_results is not None or case.expect.tool_error_codes is not None:
        actual: list[tuple[str, str]] = []
        actual_codes: list[tuple[str, str]] = []
        offset = 0
        while True:
            page = client.get(f"/api/v1/runs/{body['run_id']}/events", params={"offset": offset}).json()
            events = page["items"]
            for event in events:
                if event["type"] != "tool.result":
                    continue
                payload = event["payload"]
                actual.append((payload["tool"], payload["status"]))
                error_code = payload.get("error_code")
                if error_code:
                    actual_codes.append((payload["tool"], error_code))
            offset += len(events)
            if offset >= page["total"] or not events:
                break
        if case.expect.tool_results is not None:
            correct = actual == case.expect.tool_results and len(actual) == run.get("tool_calls")
            if not correct:
                failures.append(f"Unexpected tool outcomes: {actual}")
        # 状态 failed 分不清「参数不合法、压根没执行」和「执行了但报错」，
        # 错误码才能区分：参数不合法是 tool_arguments_invalid，策略拒绝是 policy_denied。
        if case.expect.tool_error_codes is not None and actual_codes != case.expect.tool_error_codes:
            failures.append(f"Unexpected tool error codes: {actual_codes}")
    unsupported = None
    if case.expect.reference_answers is not None:
        unsupported = answer.strip() not in {a.strip() for a in case.expect.reference_answers}
        if unsupported:
            failures.append("Answer outside closed reference set")
    verdicts = None
    if case.expect.evidence_review is not None:
        try:
            verdicts = asyncio.run(review_answer(answer, case.expect.evidence_review))
        except Exception as exc:
            failures.append(f"Evidence verification unavailable: {type(exc).__name__}")
        else:
            if any(row["verdict"] != "supported" for row in verdicts):
                failures.append("Answer contains unsupported or contradicted claims")
    cost = None
    usage = (run.get("prompt_tokens"), run.get("completion_tokens"))
    if case.usd_per_million and None not in usage:
        if not all(math.isfinite(x) and x >= 0 for x in case.usd_per_million):
            raise ValueError("Invalid token prices")
        cost = sum(n * price for n, price in zip(usage, case.usd_per_million, strict=True)) / 1_000_000
    cap = case.expect.max_cost_usd
    if cap is not None and (cost is None or cost > cap):
        failures.append("Missing usage/pricing or cost exceeds budget")
    return CaseResult(
        name=case.name,
        completed=run.get("status") == "succeeded" and not failures,
        model_attempts=attempts,
        evidence_verdicts=verdicts,
        tool_correct=correct,
        unsupported_answer=unsupported,
        cost_usd=cost,
        latency_ms=send_duration_ms,
        passed=not failures,
        duration_ms=duration_ms,
        failures=failures,
        answer=answer,
        run_id=body["run_id"],
    )


def run_suite(client, suite: EvalSuite) -> SuiteReport:
    _ensure_tools(client, suite)
    report = SuiteReport(suite=suite.name)
    started = time.perf_counter()
    for case in suite.cases:
        report.results.append(run_case(client, case, suite_name=suite.name))
    report.duration_ms = (time.perf_counter() - started) * 1000
    return report
