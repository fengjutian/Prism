"""Narrow document work and bound repeated observations within one run."""

import json
import re
from hashlib import sha256

from app.services.agents.runtime.chat_control import signature

_FORMATS = {"visio": ".vsdx", "word": ".docx", "excel": ".xlsx", "ppt": ".pptx"}
_BINARY = (".vsdx", ".docx", ".xlsx", ".pptx", ".zip", ".pdf", ".png", ".jpg", ".jpeg")
_WEB = ("workspace.preview.", "workspace.trace_", "workspace.compare_", "workspace.verify_links")
_PROBES = ("agent.explain_tool_access", "agent_list", "shell.capabilities", "shell.environment")


def document_kind(text):
    if re.search(r"网页|网站|浏览器|前端|样式表|\b(html|css|web|website|browser)\b", text, re.I):
        return None
    kinds = [
        name
        for name, ext in _FORMATS.items()
        if re.search(rf"(?<![a-z])(?:{name}|{ext[1:]})(?![a-z])", text, re.I)
    ]
    return kinds[0] if len(kinds) == 1 else None


def focus_tools(tools, kind):
    if not kind or not tools:
        return tools
    return [s for s in tools if not s["function"]["name"].startswith(_WEB)]


def ready(data, kind):
    delivery = data.get("delivery", {})
    files = delivery.get("verified_outputs", {})
    return bool(
        kind
        and not data.get("unverified")
        and any(name.lower().endswith(_FORMATS[kind]) for name in files)
        and all(name in files for name in delivery.get("expected_outputs", ()))
    )


def optional_check(data, call, text):
    delivery = data.get("delivery", {})
    if (
        not ready(data, data.get("document_kind"))
        or delivery.get("criteria")
        or delivery.get("requested")
        or re.search(r"回读|打开文件|读取文件|验证文件|校验文件|read back|verify file", text, re.I)
    ):
        return False
    ids = delivery["verified_outputs"].values()
    if call.name == "artifact.read":
        return call.arguments.get("artifact_id") in ids
    if call.name not in {"local_directory.stat", "local_directory.read_document"}:
        return False
    path = str(call.arguments.get("path", "")).replace("\\", "/")
    return bool(path) and any(data.get("artifact_paths", {}).get(key) == path for key in ids)


def blocked(data, call):
    if call.name == "local_directory.read" and str(call.arguments.get("path", "")).lower().endswith(_BINARY):
        return "binary_read"
    if data.get("observations", {}).get(signature(call), {}).get("count", 0) >= 2:
        return "repeated_failure"
    return None


def track(data, call, outcome, turn):
    if outcome.error_code in {"binary_read", "repeated_failure", "already_applied", "user_steering"}:
        return
    result = outcome.result
    success = outcome.status == "succeeded" and not (
        isinstance(result, dict)
        and (
            result.get("ok") is False
            or result.get("matched") is False
            or result.get("success") is False
            or result.get("exit_code") not in (None, 0)
        )
    )
    observations = data.setdefault("observations", {})
    key = signature(call)
    digest = sha256(
        json.dumps([outcome.status, outcome.error_code, result], sort_keys=True, default=str).encode()
    ).hexdigest()
    prior = observations.get(key, {})
    same = prior.get("digest") == digest
    if success and not same and not call.name.startswith(_PROBES):
        data["last_evidence_turn"] = turn
        if call.name.startswith(
            (
                "local_directory.create",
                "local_directory.edit",
                "local_directory.modify",
                "local_directory.move",
                "workspace.managed_write",
                "workspace.managed_edit",
            )
        ):
            observations.clear()
    observations[key] = {"digest": digest, "count": prior.get("count", 0) + 1 if same else 1}


def review_focus(data, kind, turn, messages, tools, recorder):
    last = data.setdefault("last_evidence_turn", turn)
    stalled = turn - last > 3
    verified = ready(data, kind)
    hints = []
    if kind == "visio":
        hints.append(
            "内置 visio.create 按步骤生成基础线性 VSDX，不依赖 Visio 桌面界面或用户脚本执行权限。"
            "它不能直接表达泳道和条件分支。仅使用实际提供的工具，不能从工具缺失推断权限被拒。"
            "除非任务明确要求，不要反复探测 GUI、Python 或解包工作区。"
            "若已有文件仅为线性草稿且无可行的补全方式，交付草稿并说明缺失内容，不要声称已完成。"
        )
    if not (stalled or verified or hints):
        return messages, tools
    if verified:
        hints.append(
            "目标格式的文件已通过结构检查。立即按用户要求核对业务内容和待办，优先交付已有文件。"
            "不要把二进制文件当文本读取，不因可选预览失败而重做。明确说明未验证项。"
        )
        tools = [s for s in tools or [] if not s["function"]["name"].startswith(_PROBES)]
    if stalled:
        recorder.event("task.reassess", iteration=turn, last_evidence=last)
        hints.append(
            "连续多轮没有新证据。本轮停止调用工具，重新评估任务。列出已有成果、未完成项和具体阻塞，不得宣称未验证的成功。"
        )
        tools = None
    if messages and messages[0].get("role") == "system":
        messages = [{**messages[0], "content": messages[0]["content"] + "\n" + "\n".join(hints)}, *messages[1:]]
    return messages, tools or None
