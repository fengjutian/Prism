"""阶段自动验收（backlog 230）。

**判据是「有没有证据」，不是「模型说完成了」。**

一个目标拆成几个阶段之后，最容易出的错是「上一阶段还没坐实就往下走」：
草稿里写了「已完成」，复核就说通过了，可执行记录里根本没有对应的证据。
所以阶段验收只看三样东西——这个阶段自己的验收条件、执行记录里的证据、
模型对这些证据的逐条判断。**缺证据就不能进入下一阶段**。

判定收口在纯函数 `decide()` 里：它不碰模型、不碰数据库，
输入「模型返回的复核结果 + 这个阶段的验收条件」，输出阶段判定。
把这段单独拎出来是为了能测——「模型说通过但有一条条件没有证据」
这种分支，靠带模型的集成测试很难稳定复现。
"""

from __future__ import annotations

import re
from typing import Any

from prism_harness.context import RunContext

from app.services.agents.execution_policy import select_model
from app.services.agents.model_eval import evaluate
from app.services.agents.run_state import RunState

VERDICT_PASS = "pass"
VERDICT_REPAIR = "repair"
VERDICT_BLOCKED = "blocked"
VERDICT_INSUFFICIENT = "insufficient"

MAX_GAPS = 6
MAX_CRITERION = 300

_REVIEW_PROMPT = (
    "你是阶段验收员。逐条判断这个阶段的验收条件**有没有执行证据支持**。"
    "只认执行记录里的证据：草稿里写了不等于做到了，工具调用成功也不等于验收通过。"
    "权限不足、必须由用户决定、可能产生重复副作用时只能 blocked。"
    "每条没被证据覆盖的条件都要写进 missing。"
    '格式 {"verdict":"pass|repair|blocked","covered":[1,2],"missing":["缺的是什么"]}。'
    "covered 里写已经有证据的条件序号（从 1 开始）。"
)


def collect_evidence(ctx: RunContext, *, stage: dict[str, Any]) -> dict[str, Any]:
    """收集这个阶段能拿到的证据。

    证据全部来自**执行记录**（工具调用、写入、校验结果、待办缺口），
    不来自模型的自我陈述。阶段自己的验收条件也一并带上——
    复核时要按这个阶段的条件逐条对，不是按上一轮的全量条件。
    """
    delivery = ctx.data.get("delivery") or {}
    work = ctx.data.get("work_check")
    evidence: dict[str, Any] = {
        "stage": stage.get("id"),
        "stage_title": stage.get("title"),
        "criteria": list(stage.get("criteria") or []),
        "writes": delivery.get("writes"),
        "result": delivery.get("result"),
        "failures": delivery.get("failures"),
        "checks": delivery.get("checks"),
        "requested": delivery.get("requested"),
        "pending": getattr(work, "open_steps", 0) if work else 0,
        "completion": delivery.get("completion"),
        "tools": ctx.data.get("strategy", {}),
        "records": list(delivery.get("review_records") or [])[:20],
        "verified_files": [
            key for key, value in ctx.data.get("verified_files", {}).items() if value == "verified"
        ][:40],
        "tests_passed": (delivery.get("receipts") or {}).get("tests", {}).get("passed") is True,
        "stage_evidence": list(stage.get("evidence") or [])[:12],
    }
    paths = ctx.data.get("artifact_paths", {})
    evidence["verified_paths"] = [paths[key] for key in evidence["verified_files"] if key in paths]
    return evidence


def _supported(text: str, evidence: dict[str, Any]) -> bool:
    if re.search(
        r"测试.{0,8}(通过|成功|全绿)|(?:运行|执行).{0,4}测试|"
        r"\b(?:run tests?|tests? (?:must )?pass(?:ed)?|pytest)\b",
        text,
        re.I,
    ) and not evidence.get("tests_passed"):
        return False
    if re.search(
        r"文件.{0,8}(存在|生成|创建|导出)|(?:生成|创建|导出).{0,12}文件|"
        r"\bfile (?:[\w./-]+ )?exists?\b|\.[a-z0-9]+\s*(?:exists?|存在)|(?:生成|创建|导出).*\.[a-z0-9]+",
        text,
        re.I,
    ):
        names = re.findall(r"[a-zA-Z0-9_/-]+\.[a-zA-Z0-9]+", text)
        paths = evidence.get("verified_paths", [])
        return bool(evidence.get("verified_files")) and all(
            any(p == name or p.endswith("/" + name) for p in paths) for name in names
        )
    return True


def decide(raw: dict[str, Any], *, criteria: list[str], evidence: dict[str, Any] | None = None) -> dict[str, Any]:
    """把模型的复核结果收口成阶段判定（纯函数）。

    规则按「能不能进下一阶段」倒推：

    - 模型说 blocked → blocked（需要人介入，后面别自己往下走）；
    - 有条件没有证据覆盖 → repair（补做，而不是通过）；
    - 模型说通过但**没报覆盖情况** → insufficient（无从判断，不能放行）；
    - 模型说要补做却说不出补什么 → insufficient（同样不能放行）。
    """
    if not criteria:
        return {
            "verdict": VERDICT_INSUFFICIENT,
            "covered": [],
            "missing": ["阶段没有可检查的验收条件"],
            "reason": "no_criteria",
        }

    verdict = raw.get("verdict")
    if verdict not in (VERDICT_PASS, VERDICT_REPAIR, VERDICT_BLOCKED):
        return {
            "verdict": VERDICT_INSUFFICIENT,
            "covered": [],
            "missing": ["验收返回格式无效"],
            "reason": "invalid_verdict",
        }

    missing_raw = raw.get("missing")
    gaps: list[str] = []
    if isinstance(missing_raw, list):
        gaps = [
            str(item).strip()[:MAX_CRITERION] for item in missing_raw if isinstance(item, str) and item.strip()
        ][:MAX_GAPS]

    covered_raw = raw.get("covered")
    covered_provided = isinstance(covered_raw, list) and bool(covered_raw)
    covered: list[int] = []
    if isinstance(covered_raw, list):
        covered = sorted({item for item in covered_raw if type(item) is int and 1 <= item <= len(criteria)})

    if verdict == VERDICT_BLOCKED:
        return {
            "verdict": VERDICT_BLOCKED,
            "covered": covered,
            "missing": gaps,
            "reason": "blocked",
        }

    covered = [i for i in covered if _supported(criteria[i - 1], evidence or {})]
    if covered_provided:
        absent = [text for index, text in enumerate(criteria, 1) if index not in covered]
        if absent:
            gaps = list(dict.fromkeys(gaps + absent))[:MAX_GAPS]

    if gaps:
        return {
            "verdict": VERDICT_REPAIR,
            "covered": covered,
            "missing": gaps,
            "reason": "evidence_gap",
        }

    if verdict == VERDICT_REPAIR:
        return {
            "verdict": VERDICT_INSUFFICIENT,
            "covered": covered,
            "missing": [],
            "reason": "repair_without_gap",
        }

    if not covered_provided:
        return {
            "verdict": VERDICT_INSUFFICIENT,
            "covered": covered,
            "missing": [],
            "reason": "no_coverage_report",
        }

    return {"verdict": VERDICT_PASS, "covered": covered, "missing": [], "reason": ""}


async def accept_stage(
    gateway: Any,
    state: RunState,
    ctx: RunContext,
    stage: dict[str, Any],
    *,
    draft: str,
) -> dict[str, Any]:
    """验收一个阶段，返回判定。

    `draft` 是模型这一轮的完整回复——它只能作为**线索**，
    不能作为证据：草稿里写「已完成」而工具记录里没有对应调用时，
    复核必须判成 repair 或 insufficient。
    """
    criteria = [str(item) for item in (stage.get("criteria") or []) if str(item).strip()]
    if not criteria:
        outcome = decide({}, criteria=[])
        _record(state, ctx, stage, outcome)
        return outcome

    evidence = collect_evidence(ctx, stage=stage)
    delivery = ctx.data.get("delivery") or {}
    raw = await evaluate(
        gateway,
        state,
        _REVIEW_PROMPT,
        {
            "goal": delivery.get("goal") or state.user_message.content[:8000],
            "stage": stage.get("title"),
            "criteria": criteria,
            "evidence": evidence,
            "draft": draft[:10000],
        },
        model=select_model(state, delivery, "review"),
    )
    outcome = decide(raw, criteria=criteria, evidence=evidence)
    _record(state, ctx, stage, outcome)
    return outcome


def _record(state: RunState, ctx: RunContext, stage: dict[str, Any], outcome: dict[str, Any]) -> None:
    """把阶段判定写进事件流（现场的一部分）。"""
    state.recorder.event(
        "task.stage_acceptance",
        stage=stage.get("id"),
        title=stage.get("title"),
        verdict=outcome.get("verdict"),
        reason=outcome.get("reason"),
        covered=outcome.get("covered"),
        missing=outcome.get("missing"),
        iteration=ctx.turn,
    )
