"""Bounded execution plans. Every read, write and browser check still uses the tool gateway."""

import json
import math
import re
from uuid import uuid4

from app.services.agents.planning.work_handoff import replica_gaps
from app.services.model_providers.model_gateway import ToolCall

READ = "local_directory.read"
CREATE = "local_directory.create"
START = "workspace.preview.start"
SMOKE = "workspace.smoke_test"
LAYOUT = "workspace.compare_layout"
FILE = r"[a-zA-Z0-9_-]+\.json"


def delivery_plan(text):
    if re.search(r"不要|不允许|禁止(?:创建|写入|修改|调用)|仅举例|示例|(?:[/\\:.])[\w-]+\.(?:json|html?)", text):
        return None
    if re.search(r"只读|不要执行|不执行|仅分析|不要创建|无需执行|禁止执行|如何|怎么|[?？]", text):
        return None
    # Only infer a chain for an explicit traversal, numeric projection and
    # named output range. Never infer a writable path from file contents.
    chain = re.search(rf"({FILE})[^。]*沿\s*next[^。]*?读取\s*(\d{{1,4}})\s*条", text)
    size = re.search(r"每\s*(\d{1,3})\s*条", text)
    files = re.search(r"([a-zA-Z_-]+)1\.json\s*(?:至|到|[-~])\s*\1(\d{1,3})\.json", text)
    field = re.search(r"([\w]+)\s*的纯数字数组", text, re.ASCII)
    totals = re.search(rf"创建\s*({FILE})[^。]*合计", text)
    if chain and size and files and field and totals and "创建" in text and "null" in text:
        count, width, batches = int(chain[2]), int(size[1]), int(files[2])
        if not 0 < width <= 100 or not 0 < count <= 500 or math.ceil(count / width) != batches:
            return None
        paths = [f"{files[1]}{i}.json" for i in range(1, batches + 1)] + [totals[1]]
        if len(set(paths)) != len(paths) or chain[1] in paths:
            return None
        return {
            "kind": "numbers",
            "count": count,
            "width": width,
            "field": field[1],
            "paths": paths,
            "cursor": chain[1],
            "seen": [],
            "values": [],
            "written": 0,
            "checked": 0,
        }
    if not all(name in text for name in (START, SMOKE, LAYOUT)):
        return None
    entry = re.search(r"([\w-]+\.html?)\b", text, re.ASCII)
    click = re.search(r"点击\s*(#[\w-]+)[^。；\n]*?(#[\w-]+)\s*可见", text)
    selector = re.search(r"workspace\.compare_layout\s*(?:比较|验收)\s*([#.]?[\w-]+)", text, re.ASCII)
    viewport = re.search(r"(\d{3,4})[x×](\d{3,4})", text)
    rect = re.search(r"x=(-?\d+) y=(-?\d+) width=(\d+) height=(\d+)", text)
    if entry and click and selector and viewport and rect:
        reference = dict(zip(("x", "y", "width", "height"), map(int, rect.groups()), strict=True))
        return {
            "kind": "browser",
            "entry": entry[1],
            "checked": 0,
            "ready": False,
            "steps": [
                [START, {"entry": entry[1]}],
                [
                    SMOKE,
                    {
                        "steps": [
                            {"action": "click", "selector": click[1]},
                            {"action": "visible", "selector": click[2]},
                        ]
                    },
                ],
                [
                    LAYOUT,
                    {
                        "selector": selector[1],
                        "reference": {
                            **reference,
                            "viewport": {"width": int(viewport[1]), "height": int(viewport[2])},
                        },
                    },
                ],
            ],
        }
    return None


def _expected(plan, index):
    values, width = plan["values"], plan["width"]
    if index == len(plan["paths"]) - 1:
        return [sum(values[i : i + width]) for i in range(0, len(values), width)]
    return values[index * width : (index + 1) * width]


def next_delivery_call(plan, names):
    if not plan or plan.get("blocked") or plan.get("done"):
        return None
    if plan["kind"] == "browser":
        if not plan["ready"]:
            return None
        name, args = plan["steps"][plan["checked"]]
    else:
        index = plan["written"]
        if index == len(plan["paths"]):
            name, args = READ, {"path": plan["paths"][plan["checked"]]}
        elif len(plan["values"]) >= min(plan["count"], (index + 1) * plan["width"]):
            name, args = (
                CREATE,
                {"path": plan["paths"][index], "text": json.dumps(_expected(plan, index), allow_nan=False)},
            )
        else:
            name, args = READ, {"path": plan["cursor"]}
    if name not in names:
        plan["blocked"] = "unavailable"
        return None
    return ToolCall(id="delivery_" + uuid4().hex[:20], name=name, arguments=args)


def advance_plan(plan, call, outcome, recorder):
    if not plan or plan.get("blocked"):
        return
    browser = plan["kind"] == "browser"
    if browser and call.name in {CREATE, "local_directory.modify", "local_directory.edit"}:
        if outcome.status == "succeeded":
            plan.update(checked=0, done=False, ready=plan["ready"] or call.arguments.get("path") == plan["entry"])
        return
    if plan.get("done"):
        if (
            call.name in {CREATE, "local_directory.modify", "local_directory.edit"}
            and outcome.status == "succeeded"
        ):
            plan.update(done=False, checked=0)
        return
    expected = next_delivery_call(plan, {READ, CREATE, START, SMOKE, LAYOUT})
    if not expected or expected.name != call.name or expected.arguments != call.arguments:
        return
    result = outcome.result or {}
    try:
        if outcome.status != "succeeded" or not isinstance(result, dict):
            plan["blocked"] = "tool_failed"
        elif browser:
            if result.get({START: "running", SMOKE: "ok", LAYOUT: "matched"}[call.name]) is not True:
                plan["blocked"] = "browser_check"
            else:
                plan["checked"] += 1
                plan["done"] = plan["checked"] == len(plan["steps"])
        elif call.name == CREATE:
            plan["written"] += 1
        elif plan["written"] == len(plan["paths"]):
            actual = json.loads(result["text"])
            if (
                not isinstance(actual, list)
                or any(type(v) not in (int, float) for v in actual)
                or actual != _expected(plan, plan["checked"])
            ):
                plan["blocked"] = "content_mismatch"
            else:
                plan.setdefault("readbacks", {})[plan["paths"][plan["checked"]]] = call.id
                plan["checked"] += 1
                plan["done"] = plan["checked"] == len(plan["paths"])
        else:
            row = json.loads(result["text"])
            value, cursor = row[plan["field"]], row["next"]
            plan["seen"].append(plan["cursor"])
            last = len(plan["seen"]) == plan["count"]
            if type(value) not in (int, float) or not math.isfinite(value) or abs(value) > 1e300:
                plan["blocked"] = "invalid_number"
            elif (last and cursor is not None) or (
                not last
                and (
                    not isinstance(cursor, str)
                    or not re.fullmatch(FILE, cursor)
                    or cursor in plan["seen"] + plan["paths"]
                )
            ):
                plan["blocked"] = "invalid_chain"
            else:
                plan["values"].append(value)
                plan["cursor"] = cursor
    except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
        plan["blocked"] = "invalid_result"
    recorder.event(
        "task.batch_progress",
        kind=plan["kind"],
        processed=len(plan.get("values", [])),
        total=plan.get("count"),
        written=plan.get("written", 0),
        verified=plan["checked"],
        blocked=plan.get("blocked"),
        done=bool(plan.get("done")),
    )


def accept_delivery(data, work):
    delivery = data.get("delivery") or {}
    plan = delivery.get("execution_plan")
    if data.get("stop_reason"):
        return data["stop_reason"]
    if plan and (plan.get("blocked") or not plan.get("done")):
        return plan.get("blocked") or "unfinished_plan"
    if work and getattr(work, "failed_deliveries", None):
        return "artifact_validation"
    if (
        delivery.get("script")
        and delivery.get("writes")
        and (delivery.get("dirty") or delivery.get("result") != "passed")
    ):
        return "project_check"
    if delivery.get("review") and delivery["review"] != "pass":
        return "review_gap"
    if any(delivery.get(key) for key in ("unsupported", "failed_command", "visual", "children")):
        return "evidence_gap"
    if delivery.get("criteria_failed") or (work and work.open_steps):
        return "pending_criteria"
    if delivery.get("requested") and not delivery.get("test_evidence"):
        return "missing_tests"
    if delivery.get("flow") and not delivery.get("flow_passed"):
        return "interaction_pending"
    if replica_gaps(delivery):
        return "missing_browser_evidence"
    if data.get("unverified") or (delivery.get("restricted") and delivery.get("writes")):
        return "unverified"
    return None
