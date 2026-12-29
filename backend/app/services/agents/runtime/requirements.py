"""Check explicit execution requests against policy-filtered tools before starting a run."""

import json
import re
from collections.abc import Callable

from app.core.errors import AppError, ErrorCode
from app.services.agents.delivery.completion_gate import TEST_TOOLS

_DOCUMENTS = (
    (
        "visio",
        r"visio|vsdx",
        (
            "visio.create",
            "visio.create_flow",
            "visio.create_native_flow",
            "visio.create_native_flow_pages",
            "visio.import_json",
            "visio.import_csv",
            "visio.import_mermaid",
            "visio.import_bpmn",
            "visio.master_use",
            "visio.template_use",
        ),
    ),
    ("word", r"word|docx", ("word.create", "office.exec")),
    ("excel", r"excel|xlsx", ("excel.create", "office.exec")),
    ("ppt", r"powerpoint|pptx?", ("ppt.create", "ppt.create_deck", "office.exec")),
)
_CREATE = re.compile(
    r"生成|制作|创建|交付|导出|保存为|绘制|输出|\b(?:create|generate|deliver|export|save as)\b", re.I
)
_ADVICE = re.compile(
    r"如何|怎么|能否|是否可以|不要|无需|不用|禁止|仅分析|只读|暂不|"
    r"(?:只需|只要|仅需|只给|先给|仅提供).{0,8}(?:方案|说明|建议|分析|大纲|思路)|"
    r"\b(?:how (?:to|do|can)|explain|do not|don't|without|never)\b",
    re.I,
)


def delegated_request(text: str) -> str:
    """Keep parent history and review evidence out of the child's execution requirements."""
    if text.startswith("你是独立审查专家，不要重做任务"):
        return ""
    _, marker, body = text.partition("```json\n")
    body = body.partition("\n```")[0] if marker and "delegated_task" in body else text
    if body.startswith("{"):
        try:
            package = json.loads(body)
        except (ValueError, RecursionError):
            return text
        if isinstance(package, dict) and isinstance(package.get("delegated_task"), str):
            return package["delegated_task"]
    return text


def check_task_requirements(
    text: str,
    names: set[str],
    *,
    mode: str = "craft",
    diagnose: Callable[[str], AppError | None] | None = None,
    native_word_export: bool = False,
) -> None:
    """检查任务描述里点名的能力当前是否真的可用。

    ``native_word_export`` 表示这一轮由平台自己把最终回复转成可下载的 Word
    文档（见 conversations/word_export.py）。那时提示词里已经明确让模型
    不要调用任何文档工具，再要求 ``word.create`` 只会把这条流程拦死。
    """
    missing = []
    for clause in re.split(r"[。；;\n！？!?]", text[:8000]):
        if _ADVICE.search(clause):
            continue
        action = _CREATE.search(clause)
        if action and not re.search(
            r"教程|代码|脚本|提示词|操作步骤|大纲|\b(?:tutorial|script|code|instructions|outline)\b", clause, re.I
        ):
            for kind, pattern, doc_tools in _DOCUMENTS:
                if kind == "word" and native_word_export:
                    continue
                if not re.search(rf"(?<![a-z])(?:{pattern})(?![a-z])", clause[action.end() :], re.I):
                    continue
                if not any(tool in names for tool in doc_tools) and not names.intersection(
                    {"workspace.managed_run", "shell.exec"}
                ):
                    missing.append(doc_tools[0])
        if re.search(r"运行测试|执行测试|跑测试|\brun (?:the )?tests\b", clause, re.I) and not TEST_TOOLS & names:
            missing.append("workspace.run_script")
        if re.search(r"联网搜索|上网搜索|\bsearch the web\b", clause, re.I) and not names.intersection(
            {"web_search", "browser.navigate"}
        ):
            missing.append("web_search")
    if not missing:
        return
    required = list(dict.fromkeys(missing))
    details = {"missing_tools": required}
    tools = ", ".join(required)
    if mode != "craft" and required != ["web_search"]:
        raise AppError(
            ErrorCode.TOOL_DISABLED,
            f"当前模式只读。请切换到 Craft 模式，并确认当前 Agent 可使用 {tools} 后再执行。",
            status_code=409,
            details=details,
        )
    if required == ["web_search"]:
        raise AppError(
            ErrorCode.TOOL_DISABLED,
            "任务尚未开始。请在当前 Agent 的工具权限中开启联网搜索 (web_search)，然后重试。",
            status_code=409,
            details=details,
        )
    if (
        diagnose
        and len(required) == 1
        and any(required[0] in doc_tools for _, _, doc_tools in _DOCUMENTS)
        and (blocker := diagnose(tools))
    ):
        raise blocker
    raise AppError(
        ErrorCode.TOOL_DISABLED,
        f"任务尚未开始。本轮无法使用 {tools}，请检查会话限制和当前 Agent 的工具权限。",
        status_code=409,
        details=details,
    )
