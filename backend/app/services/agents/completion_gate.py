"""Serializable pre-delivery decisions. Never store prompts, arguments or tool output in events."""

MAX_SUPPLEMENTS = 3
TEST_TOOLS = {"workspace.run_script", "workspace.managed_run", "shell.exec"}
WRITE_TOOLS = {
    "local_directory.modify", "local_directory.create", "local_directory.edit", "local_directory.move",
    "workspace.managed_write", "workspace.managed_edit",
}


def completion_state(d, pending):
    available = set(d.get("available_tools", ())) - d["failures"].keys()
    receipts = d.get("receipts", {})
    criteria = []
    steps = []

    def check(key, passed, tools, instruction, count=1):
        evidence = receipts.get(key)
        criteria.append({
            "name": key,
            "status": "verified" if passed else "pending",
            "remaining": 0 if passed else count,
            "evidence": [evidence] if evidence else [],
        })
        if not passed and available.intersection(tools):
            steps.append(instruction)

    if d.get("replica"):
        wrote = d["writes"] > d.get("goal_writes", 0)
        check("files", wrote, WRITE_TOOLS, "在授权工作区交付网站文件")
        check("runtime", wrote and d.get("site_runtime"), {"workspace.smoke_test"} if wrote else (),
              "运行 workspace.smoke_test 验证页面")
        compare = {"workspace.compare_layout", "browser.compare_screenshots"} if wrote else set()
        if d.get("visual_difference"):
            compare.discard("browser.compare_screenshots")
            compare.update(WRITE_TOOLS)
        check("visual", wrote and d.get("site_comparison"), compare,
              "核对原站与本地截图差异，修复后重新验证" if d.get("visual_difference") else "对比原站与本地页面")
    if d.get("requested"):
        check("tests", d.get("test_evidence"), TEST_TOOLS, "执行用户要求的测试或构建并提供结果")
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
        "status": "blocked" if blockers else "in_progress" if remaining else "verified" if criteria else "unconfirmed",
        "acceptance_criteria": criteria,
        "remaining": remaining,
        "blockers": blockers,
        "can_continue": bool(steps and not blockers),
        "steps": steps if not blockers else [],
        "attempt": attempt,
    }
