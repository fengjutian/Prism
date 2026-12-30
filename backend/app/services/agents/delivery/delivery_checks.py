"""Task-level evidence and bounded checks. Executions go through the normal tool gateway."""

import re
from uuid import uuid4

from app.services.agents.delivery.artifact_checks import requested_files
from app.services.agents.delivery.completion_gate import (
    TEST_TOOLS,
    WRITE_TOOLS,
    completion_state,
    executed_check,
    requested_checks,
    verified_output_names,
)
from app.services.agents.delivery.feature_audit import findings, observe_audit
from app.services.agents.delivery.project_watch import project_terms, suggestions, track_project
from app.services.agents.planning.delivery_plan import accept_delivery
from app.services.agents.planning.work_handoff import observe_result, replica_gaps
from app.services.model_providers.model_gateway import ToolCall

SCRIPT = "workspace.run_script"
MANAGED = "workspace.managed_run"
ALTERNATIVES = (
    {"local_directory.read", "local_directory.read_many", "local_directory.read_document"},
    {"workspace.smoke_test", "workspace.check_links", "workspace.preview.diagnose"},
    {"browser.navigate", "web.fetch", "web.search"},
    {"workspace.run_script", "workspace.managed_run"},
)


def diagnosis(code):
    code = str(code or "").lower()
    for group, terms in (
        ("authorization", ("denied", "approval", "forbidden", "unauthorized", "permission", "guardrail")),
        ("budget", ("quota", "limit", "budget")),
        ("environment", ("not_found", "missing", "unavailable", "executor", "dependency")),
        ("transient", ("timeout", "network", "connection", "busy")),
        ("validation", ("invalid", "check_failed", "validation")),
    ):
        if any(token in code for token in terms):
            return group
    return "unknown"


def goal_checks(text, restricted, child):
    actionable = (
        not restricted
        and not child
        and not re.search(
            r"只读|(?:仅|只|先)(?:做|给|需|要)?(?:分析|检查|建议|方案|评估|说明|解释)|"
            r"不要执行|不要运行|不要跑|不运行|无需执行|禁止|暂不|如何|怎么|能否|是否|[?？]\s*$|"
            r"\b(?:how (?:to|do)|explain|read.only|don't|do not|never)\b",
            text,
            re.I,
        )
    )
    replica = bool(
        actionable
        and re.search(r"(?:复刻|仿制|克隆).{0,40}(?:网站|网页|站点|https?://)", text, re.S)
        and not re.search(r"不(?:要|用|需|必|能)", text)
    )
    requested = bool(
        actionable
        and not re.search(r"不(?:要|用|需|必|能)?(?:运行|跑|执行)|无需(?:运行|跑|执行)", text)
        and requested_checks(text)
    )
    return replica, requested, actionable


def initialize(state, ctx, names):
    data = ctx.data
    if "delivery" in data:
        return
    options = getattr(state.run, "chat_controls", None) or {}
    files = options.get("test_files") or []
    script = options.get("test_script") if files else None
    text = state.user_message.content
    restricted = bool(
        re.search(r"仅分析|只读检查|不要修改|暂不修改|不要执行|do not (?:edit|modify|run)", text, re.I)
    )
    replica, requested, actionable = goal_checks(text, restricted, getattr(state.run, "parent_run_id", None))
    data["delivery"] = {
        "expected_outputs": requested_files(text)
        if not restricted and not getattr(state.run, "parent_run_id", None)
        else [],
        "replica": replica,
        "flow": [{k: v for k, v in step.items() if v} for step in options.get("check_steps", [])]
        if options.get("project_mode")
        else [],
        "unattended": bool(options.get("unattended")),
        "strict": bool(
            replica
            or requested
            or options.get("project_mode")
            or options.get("unattended")
            or options.get("independent_review")
            or re.search(r"开发|测试|修复|执行|部署|修改|创建|实现|implement|run tests|fix the", text, re.I)
        ),
        "project": bool(options.get("project_mode"))
        and not re.search("不要读取|不要扫描|不要访问|不访问|do not read", text, re.I),
        "terms": project_terms(text) if options.get("project_mode") else [],
        "tool": MANAGED if MANAGED in names and SCRIPT not in names else SCRIPT,
        "script": script,
        "files": files,
        "dirty": False,
        "checks": 0,
        "result": "",
        "restricted": restricted,
        "failures": {},
        "repairs": 0,
        "writes": 0,
        "requested": requested,
        "requested_checks": requested_checks(text) if requested else [],
        "actionable": actionable,
        "available_tools": sorted(names),
    }
    if (
        script
        or data.get("profile", {}).get("intent") in {"code", "action"}
        or data.get("profile", {}).get("complexity") == "complex"
    ):
        state.recorder.event(
            "task.preflight",
            iteration=ctx.turn,
            read=bool({"local_directory.read", "workspace.managed_read"}.intersection(names)),
            write=bool(WRITE_TOOLS.intersection(names)),
            script=script,
            script_available=data["delivery"]["tool"] in names,
            file_count=len(files),
            restricted=restricted,
        )


def environment_facts(available: set[str]) -> str:
    facts = []
    if available & {
        "local_directory.read",
        "local_directory.list",
        "local_directory.glob",
        "local_directory.grep",
    }:
        facts.append("本地授权目录可读")
    if available & {
        "local_directory.create",
        "local_directory.edit",
        "local_directory.modify",
        "local_directory.mkdir",
        "workspace.managed_write",
        "workspace.managed_edit",
    }:
        facts.append("本地文件可写")
    documents = [
        name
        for name in (
            "visio.create_native_flow",
            "visio.create_native_flow_pages",
            "visio.create_flow",
            "visio.create",
            "visio.import_json",
            "visio.import_csv",
            "visio.import_mermaid",
            "visio.import_bpmn",
            "visio.master_use",
            "visio.template_use",
            "word.create",
            "excel.create",
            "ppt.create",
        )
        if name in available
    ]
    if documents:
        facts.append("可生成：" + "、".join(documents))
    inspectors = [name for name in ("visio.flow_read", "visio.flow_validate", "visio.read") if name in available]
    if inspectors:
        facts.append("可回读/校验：" + "、".join(inspectors))
    if available & {"workspace.run_script", "workspace.managed_run", "shell.exec", "host.exec"}:
        facts.append("可执行命令或脚本")
    if available & {"web_search", "web_fetch", "browser.navigate"}:
        facts.append("可联网检索")
    if not facts:
        return ""
    return "环境事实（平台已确认，不要重复探测）：" + "；".join(facts) + "。"


def guidance(state, ctx, names):
    initialize(state, ctx, names)
    data = ctx.data
    d = data["delivery"]
    if d.get("goal") and d["goal"] != d.get("checked_goal"):
        d["replica"], d["requested"], d["actionable"] = goal_checks(
            d["goal"], d["restricted"], getattr(state.run, "parent_run_id", None)
        )
        d["checked_goal"] = d["goal"]
        d["requested_checks"] = requested_checks(d["goal"]) if d["requested"] else []
        for key in (
            "receipts",
            "completion",
            "visual_difference",
            "failure_streak",
            "review_records",
            "review_retry",
            "coverage",
            "extra_turns",
        ):
            d.pop(key, None)
        d.pop("site_runtime", None)
        d.pop("site_comparison", None)
    available = set(names) | {spec["function"]["name"] for spec in getattr(state, "deferred_specs", ()) or ()}
    d["available_tools"] = sorted(available)
    tips = suggestions(d)
    if d["strict"] or d["project"] or d["script"] or data.get("profile", {}).get("complexity") == "complex":
        facts = environment_facts(available)
        if facts:
            tips.append(facts)
    if not d["restricted"] and (missing := replica_gaps(d)):
        if "browser.compare_screenshots" in available:
            tips.append(
                "遇到时钟、轮播等动态内容，固定视口和滚动位置，稍后再截一次原站作为 baseline_repeat。"
                "不能用复刻站截图替代。动态区域超限时先稳定页面再比较，并说明未核实区域。"
            )
        tips.append(
            "在授权范围内主动完成：" + "、".join(missing) + "。已有成果不要重复写入，受阻时说明缺少的验证。"
        )
    elif d["actionable"] and d["strict"] and not d["restricted"] and available:
        tips.append(
            "提交前核对用户目标、待办和工具结果。仍有已授权且可执行的步骤时直接推进，"
            "不要把计划当成交付。遇到权限、预算或必要信息缺失时停止相关操作并说明阻塞。"
        )
    if d.get("flow"):
        tips.append("用户已配置本地交互验收流程。先启动授权工作区的本地预览，交付前系统将按步骤检查。")
    if d.get("sources") and findings(d):
        tips.append(
            "静态扫描发现疑似入口缺失、空实现、未绑定按钮或接口未匹配。请检查相关引用及前后端路由，不要直接视为缺陷。"
        )
    if d["script"]:
        tips.append(
            "自动验收已启用。先检查授权目录、package.json、依赖及所需脚本。仅按用户目标修改，"
            "提交最终答案前系统将对本轮本地修改调用隔离的 npm run " + d["script"] + "。不要改变测试以伪造通过。"
        )
    if d["restricted"]:
        tips.append("用户限制了修改或执行。先遵守限制，若任务需要变更请先澄清。")
    if d.get("gaps") and not d["restricted"]:
        tips.append(
            "补齐尚未落实的步骤："
            + "、".join(d.pop("gaps"))
            + "。直接使用已授权工具，不重复已完成的操作，受阻时说明原因。"
        )
    failed = data.get("replan")
    if failed:
        reason = d["failures"].get(failed, "unknown")
        alternatives = sorted(
            {n for group in ALTERNATIVES if failed in group for n in group if n != failed and n in names}
        )
        if reason in {"authorization", "budget"}:
            tips.append("遇到权限、审批或预算阻塞，停止相关操作，列出需用户解决的条件，不得通过替代工具绕过。")
            alternatives = []
        elif alternatives:
            tips.append("仅在操作范围、目标和数据边界不变时，评估可用替代工具：" + ", ".join(alternatives))
        state.recorder.event(
            "task.diagnosis", iteration=ctx.turn, tool=failed, category=reason, alternatives=alternatives
        )
    if d["result"] == "failed" and not d["dirty"] and d["checks"] < 3:
        tips.append(
            "上次项目检查未通过。依据编译或测试错误仅修正相关源码，补充未完成的步骤后再验收；"
            "缺少依赖、权限或需外部输入时报告阻塞，不要盲重试。"
        )
    if data.get("profile", {}).get("complexity") == "complex":
        tips.append(
            "逐项对照原始要求和最新补充，发现遗漏时用 write_todos 补齐步骤并执行。"
            "发现偏离目标时回到原范围，交付时区分已验证、未通过与待确认。"
        )
    return tips


def written_file(call, result):
    """本轮写入授权工作区的文件：写入成功本身就是「文件已落地」的证据。

    只有报告了 bytes_written 的工具才看字节数——写了个空文件不算交付。
    没有 path 的写入工具（如 managed_write）不记：它产出的是托管产物，
    走的是另一条证据链。
    """
    arguments = getattr(call, "arguments", None) or {}
    path = arguments.get("destination") if call.name == "local_directory.move" else arguments.get("path")
    if not isinstance(path, str) or not path.strip():
        return None
    written = result.get("bytes_written")
    if isinstance(written, int) and written <= 0:
        return None
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    if not name:
        return None
    return {
        "name": name,
        "path": path,
        "tool": call.name,
        "call_id": getattr(call, "id", None),
        "bytes_written": written,
    }


def record(ctx, call, outcome, bad, recorder):
    d = ctx.data.get("delivery")
    if not d:
        return
    result = outcome.result if isinstance(outcome.result, dict) else {}
    d.pop("completion", None)
    receipts = d.setdefault("receipts", {})
    receipt = {"tool": call.name, "call_id": getattr(call, "id", None), "turn": ctx.turn}
    track_project(d, call, result, bad, recorder, ctx.turn)
    observe_result(d, call, result, bad, recorder, ctx.turn)
    if d.get("replica") and d["writes"] > d.get("goal_writes", 0):
        if call.name == "workspace.smoke_test":
            receipts["runtime"] = receipt
            d["site_runtime"] = not bad and result.get("ok") is True
        elif call.name == "workspace.compare_layout":
            receipts["visual"] = receipt
            d["site_comparison"] = not bad and result.get("matched") is True and not d.get("visual_difference")
        elif call.name == "browser.compare_screenshots":
            ratio = result.get("changed_ratio")
            valid = not bad and type(ratio) in (float, int) and 0 <= ratio <= 1
            receipts["visual"] = {
                **receipt,
                "changed_ratio": ratio if valid else None,
                **{
                    key: result[key]
                    for key in (
                        "stable_changed_ratio",
                        "dynamic_ratio",
                        "within_tolerance",
                        "excessive_motion",
                        "changed_limit",
                        "channel_tolerance",
                        "dynamic_limit",
                    )
                    if key in result
                },
            }
            d["site_comparison"] = valid and result.get("within_tolerance", ratio == 0) is True
            d["visual_difference"] = valid and not d["site_comparison"]
    observe_audit(d, call, result, bad, recorder, ctx.turn)
    d["failure_streak"] = d.get("failure_streak", 0) + 1 if bad else 0
    if bad:
        d["failures"][call.name] = diagnosis(outcome.error_code or "check_failed")
    else:
        d["failures"].pop(call.name, None)
    if call.name in WRITE_TOOLS and not bad:
        ctx.data.pop("validation_passed", None)
        d["test_evidence"] = False
        if call.name.startswith("workspace.managed_") and d["script"] and not d["checks"]:
            d["tool"] = MANAGED
        d["writes"] += 1
        if (item := written_file(call, result)) is not None:
            d.setdefault("written_files", {})[item["name"]] = item
        receipts.clear()
        receipts["files"] = receipt
        d.pop("visual_difference", None)
        d.pop("site_runtime", None)
        d.pop("site_comparison", None)
        if d.get("flow_passed"):
            d["flow_passed"] = False
            d["flow_started"] = False
        d["dirty"] = True
        if d["restricted"]:
            recorder.event("task.drift", iteration=ctx.turn, reason="write_despite_restriction")
    if call.name in TEST_TOOLS and (kind := executed_check(call)):
        passed = not bad and result.get("exit_code") == 0 and result.get("status", "succeeded") == "succeeded"
        receipts[kind] = {**receipt, "passed": passed}
        required = d.get("requested_checks") or (["tests"] if d.get("requested") else [kind])
        d["test_evidence"] = all(receipts.get(key, {}).get("passed") for key in required)
    if (
        call.name == MANAGED
        and not d["script"]
        and result.get("exit_code") is not None
        and not call.arguments.get("output")
        and call.arguments.get("files")
    ):
        d.update(tool=MANAGED, script=call.arguments.get("script"), files=call.arguments["files"])
    if call.name != d.get("tool", SCRIPT) or not d["script"]:
        return
    args = call.arguments
    files = args.get("files")
    if not isinstance(files, list) or not all(isinstance(item, str) for item in files):
        return
    if args.get("script") != d["script"] or sorted(files) != sorted(d["files"]):
        return
    d["checks"] += 1
    d["dirty"] = False
    passed = not bad and result.get("exit_code") == 0 and result.get("status", "succeeded") == "succeeded"
    d["result"] = "passed" if passed else "failed" if not bad or result.get("exit_code") is not None else "blocked"
    recorder.event(
        "task.project_check",
        iteration=ctx.turn,
        script=d["script"],
        attempt=d["checks"],
        status=d["result"],
        exit_code=result.get("exit_code"),
    )


def next_check(ctx, names):
    d = ctx.data["delivery"]
    if not d["script"] or not d["dirty"] or d["restricted"] or d["result"] == "blocked":
        return None
    tool = d.get("tool", SCRIPT)
    if tool not in names or d["checks"] >= 3:
        d["result"] = "blocked"
        return None
    return ToolCall(
        id="check_" + uuid4().hex[:20], name=tool, arguments={"files": d["files"], "script": d["script"]}
    )


def needs_repair(ctx):
    d = ctx.data["delivery"]
    if d["result"] != "failed" or d["checks"] >= 3 or d["repairs"] >= d["checks"] or d["dirty"]:
        return False
    d["repairs"] += 1
    return True


def complete_plan(ctx, state, work):
    """Allow another correction only when the remaining work has decreased."""
    d = ctx.data["delivery"]
    gate = completion_state(d, work.open_steps)
    d["completion"] = gate
    if gate["acceptance_criteria"]:
        state.recorder.event("task.completion_gate", iteration=ctx.turn, **gate)
    if not gate["can_continue"]:
        if gate["blockers"] in (["limit"], ["no_progress"]):
            state.recorder.event(
                "task.supplement_stopped",
                iteration=ctx.turn,
                remaining=gate["remaining"],
                reason=gate["blockers"][0],
            )
        return False
    attempt = gate["attempt"] + 1
    d.update(supplemented={"attempt": attempt, "remaining": gate["remaining"]}, gaps=gate["steps"])
    state.recorder.event("task.supplement", iteration=ctx.turn, steps=gate["steps"], attempt=attempt)
    return True


def delivery_report(ctx, state, work):
    d = ctx.data.get("delivery")
    if not d or not (
        d.get("replica")
        or d.get("expected_outputs")
        or d.get("execution_plan")
        or ctx.data.get("incomplete_reason")
        or (work and work.open_steps)
        or d.get("flow")
        or d.get("review")
        or d["script"]
        or d.get("criteria_failed")
        or d["requested"]
        or ctx.data.get("strategy")
        or ctx.data.get("planned")
    ):
        return
    reasons = []
    if ctx.data.get("incomplete_reason"):
        reasons.append(ctx.data["incomplete_reason"])
    if replica_gaps(d):
        reasons.append("missing_replica_evidence")
    if d.get("flow") and not d.get("flow_passed"):
        reasons.append("interaction_pending")
    if d.get("review") and d["review"] != "pass":
        reasons.append("review_gap")
    if d.get("criteria_failed"):
        reasons.append("criteria_gap")
    if work and work.outstanding:
        reasons.append("unfinished_steps")
    if ctx.data.get("unverified"):
        reasons.append("unverified_artifacts")
    if d["restricted"] and d["writes"]:
        reasons.append("scope_drift")
    if d["script"] and d["writes"] and (d["dirty"] or d["result"] != "passed"):
        reasons.append("project_check")
    if d["requested"] and not d.get("test_evidence"):
        reasons.append("missing_test_evidence")
    if d["failures"]:
        reasons.append("tool_failure")
    if d.get("unsupported") or d.get("failed_command") or d.get("visual") or d.get("children"):
        reasons.append("evidence_gap")
    gate = completion_state(d, work.open_steps if work else 0)
    verified = verified_output_names(d)
    missing = [name for name in d.get("expected_outputs", []) if name not in verified]
    if missing:
        reasons.append("missing_requested_outputs")
    evidence = bool(
        (d.get("execution_plan") or {}).get("done")
        or d.get("test_evidence")
        or d["result"] == "passed"
        or ctx.data.get("validation_passed")
        or "verified" in ctx.data.get("verified_files", {}).values()
    )
    state.recorder.event(
        "task.delivery",
        status="incomplete"
        if missing or accept_delivery(ctx.data, work)
        else "verified"
        if evidence and not reasons
        else "unconfirmed",
        missing_outputs=missing,
        reasons=reasons,
        acceptance_criteria=gate["acceptance_criteria"],
        reviewed_criteria=[
            {"index": index, "covered": index in d.get("coverage", [])}
            for index in range(1, len(d.get("criteria", [])) + 1)
        ],
        blockers=gate["blockers"],
        checks=d["checks"],
        repairs=d["repairs"],
        writes=d["writes"],
        artifacts=len(ctx.data.get("verified_files", {})),
        pending=work.open_steps if work else 0,
    )
