"""Serializable pre-delivery decisions. Never store prompts, arguments or tool output in events."""

import re

MAX_SUPPLEMENTS = 3
TEST_TOOLS = {"workspace.run_script", "workspace.managed_run", "shell.exec"}
WRITE_TOOLS = {
    "local_directory.modify",
    "local_directory.create",
    "local_directory.edit",
    "local_directory.move",
    "workspace.managed_write",
    "workspace.managed_edit",
}


def requested_checks(text):
    names = []
    if re.search(r"运行测试|跑测试|执行测试|run (?:the )?tests\b", text, re.I):
        names.append("tests")
    if "运行构建" in text:
        names.append("build")
    return names


def executed_check(call):
    args = getattr(call, "arguments", {})
    if call.name == "shell.exec":
        command = str(args.get("command", "")).strip()
        if re.search(r"[;&|>\x60\n]", command):
            return None
        if re.match(r"^(?:python[3]? -m )?(?:pytest|unittest)\b|^(?:npx )?(?:jest|vitest)\b", command):
            return "tests"
        match = re.match(r"^(?:npm|pnpm|yarn|bun|cargo|go|dotnet)(?: run)? (\S+)", command)
        script = match[1] if match else ""
    else:
        script = str(args.get("script", ""))
    if re.match(r"^(?:test|pytest|vitest|jest)(?:$|:)", script):
        return "tests"
    return "build" if re.match(r"^build(?:$|:)", script) else None


def verified_readbacks(delivery):
    """Only the deterministic batch plan compares each readback with its expected content."""
    plan = delivery.get("execution_plan") or {}
    if plan.get("kind") != "numbers" or not plan.get("done") or plan.get("blocked"):
        return {}
    paths = plan["paths"]
    receipts = plan.get("readbacks", {})
    if plan["checked"] != len(paths) or not all(receipts.get(path) for path in paths):
        return {}
    return {path: receipts[path] for path in paths}


def verified_output_names(delivery):
    """已核实的交付文件：托管产物、批量计划的回读、本轮写入授权工作区的文件。

    第三种来源最容易被漏掉：普通 Agent 的交付路径是 local_directory.create，
    它不产生 ToolArtifact，只在工作区落文件。漏了它，「文件存在」这条验收条件
    就永远缺证据——补跑几轮后运行被判成未交付，而文件其实就在那儿。
    """
    delivery = delivery or {}
    names = set(delivery.get("verified_outputs", {}).keys())
    names |= set(verified_readbacks(delivery).keys())
    names |= set((delivery.get("written_files") or {}).keys())
    return names


def completion_state(d, pending):
    available = set(d.get("available_tools", ())) - d["failures"].keys()
    receipts = d.get("receipts", {})
    criteria = []
    steps = []

    def check(key, passed, tools, instruction, count=1):
        evidence = receipts.get(key)
        criteria.append(
            {
                "name": key,
                "status": "verified" if passed else "pending",
                "remaining": 0 if passed else count,
                "evidence": [evidence] if evidence else [],
            }
        )
        if not passed and available.intersection(tools):
            steps.append(instruction)

    local = verified_readbacks(d)
    written = d.get("written_files") or {}
    for name in d.get("expected_outputs", []):
        artifact = d.get("verified_outputs", {}).get(name)
        delivered = bool(artifact or name in local or name in written)
        check("output:" + name, delivered, WRITE_TOOLS, "补齐并校验用户要求的文件")
        if artifact:
            criteria[-1]["evidence"] = [{"artifact_id": artifact}]
        elif name in local:
            criteria[-1]["evidence"] = [{"call_id": local[name], "path": name}]
        elif name in written:
            criteria[-1]["evidence"] = [
                {"call_id": written[name].get("call_id"), "path": written[name].get("path", name)}
            ]
    if d.get("replica"):
        wrote = d["writes"] > d.get("goal_writes", 0)
        check("files", wrote, WRITE_TOOLS, "在授权工作区交付网站文件")
        check(
            "runtime",
            wrote and d.get("site_runtime"),
            {"workspace.smoke_test"} if wrote else (),
            "运行 workspace.smoke_test 验证页面",
        )
        compare = {"workspace.compare_layout", "browser.compare_screenshots"} if wrote else set()
        if d.get("visual_difference"):
            compare.discard("browser.compare_screenshots")
            compare.update(WRITE_TOOLS)
        check(
            "visual",
            wrote and d.get("site_comparison"),
            compare,
            "核对原站与本地截图差异，修复后重新验证" if d.get("visual_difference") else "对比原站与本地页面",
        )
    if d.get("requested"):
        for name in d.get("requested_checks") or ["tests"]:
            passed = receipts.get(name, {}).get("passed", d.get("test_evidence"))
            check(name, passed, TEST_TOOLS, "运行项目测试" if name == "tests" else "运行项目构建")
    if pending:
        check("todos", False, available, "复查并处理未完成的待办", pending)

    remaining = sum(item["remaining"] for item in criteria)
    blockers = sorted(set(d["failures"].values()) & {"authorization", "budget"})
    previous = d.get("supplemented") or {}
    if previous is True:  # Older checkpoints allowed only one correction.
        previous = {"attempt": MAX_SUPPLEMENTS}
    attempt = previous.get("attempt", 0)
    if d["restricted"] or not d.get("actionable"):
        blockers.append("restricted")
    if d["result"] in {"failed", "blocked"}:
        blockers.append("project_check")
    if d.get("stalled"):
        blockers.append("stalled")
    if remaining and not blockers:
        if not steps:
            blockers.append("no_available_tool")
        elif attempt >= MAX_SUPPLEMENTS:
            blockers.append("limit")
        elif remaining >= previous.get("remaining", remaining + 1):
            blockers.append("no_progress")
    return {
        "status": "blocked"
        if blockers
        else "in_progress"
        if remaining
        else "verified"
        if criteria
        else "unconfirmed",
        "acceptance_criteria": criteria,
        "remaining": remaining,
        "blockers": blockers,
        "can_continue": bool(steps and not blockers),
        "steps": steps if not blockers else [],
        "attempt": attempt,
    }
