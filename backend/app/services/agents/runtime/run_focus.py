"""Narrow document work and bound repeated observations within one run."""

import json
import re
from hashlib import sha256

from app.services.agents.runtime.chat_control import signature

_FORMATS = {"visio": ".vsdx", "word": ".docx", "excel": ".xlsx", "ppt": ".pptx"}
_BINARY = (".vsdx", ".docx", ".xlsx", ".pptx", ".zip", ".pdf", ".png", ".jpg", ".jpeg")
_WEB = ("workspace.preview.", "workspace.trace_", "workspace.compare_", "workspace.verify_links")
_PROBES = ("agent.explain_tool_access", "agent_list", "shell.capabilities", "shell.environment")
_OBSERVATIONS = (
    "agent.",
    "artifact.files",
    "artifact.list",
    "artifact.read",
    "code.",
    "knowledge_",
    "local_directory.glob",
    "local_directory.grep",
    "local_directory.list",
    "local_directory.read",
    "local_directory.stat",
    "visio.check_flow",
    "visio.check_lanes",
    "visio.inspect",
    "visio.shape_data_get",
    "visio.check_links",
    "visio.check_overlap",
    "visio.check_contrast",
    "visio.check_reading_order",
    "visio.audit",
    "visio.layer_list",
    "visio.stencil_list",
    "visio.master_list",
    "visio.template_list",
    "visio.flow_diff",
    "visio.flow_read",
    "visio.flow_validate",
    "visio.read",
    "web_fetch",
    "web_search",
    "workspace.compare_",
    "workspace.preview.",
    "workspace.trace_",
    "workspace.verify_links",
)
_WRITES = (
    "local_directory.create",
    "local_directory.edit",
    "local_directory.modify",
    "local_directory.move",
    "local_directory.mkdir",
    "local_directory.download",
    "workspace.managed_write",
    "workspace.managed_edit",
    "workspace.managed_deliver",
    "workspace.managed_run",
    "workspace.run_script",
    "workspace.export_zip",
    "shell.exec",
    "host.exec",
    "visio.create",
    "visio.create_flow",
    "visio.create_native_flow",
    "visio.create_native_flow_pages",
    "visio.flow_patch",
    "visio.shape_data_set",
    "visio.set_alt_text",
    "visio.add_comment",
    "visio.add_link",
    "visio.add_page_link",
    "visio.layer_add",
    "visio.layer_assign",
    "visio.layer_delete",
    "visio.master_use",
    "visio.template_use",
    "visio.flow_extract",
    "visio.flow_extract_subflow",
    "visio.flow_merge",
    "visio.import_json",
    "visio.import_csv",
    "visio.import_mermaid",
    "visio.import_bpmn",
    "visio.node_delete",
    "visio.edge_delete",
    "visio.node_rename",
    "visio.node_style",
    "visio.edge_style",
    "visio.node_move",
    "visio.auto_layout",
    "visio.align",
    "visio.distribute",
    "visio.connector_route",
    "visio.connector_waypoints",
    "visio.connector_glue",
    "visio.page_fit",
    "visio.apply_theme",
    "visio.set_page",
    "visio.add_legend",
    "visio.add_title",
    "visio.lane_add",
    "visio.lane_remove",
    "visio.lane_rename",
    "visio.lane_reorder",
    "visio.page_add",
    "visio.page_delete",
    "visio.page_rename",
    "visio.page_reorder",
    "visio.page_duplicate",
    "visio.export_pdf",
    "visio.export_png",
    "visio.export_svg",
    "visio.export_json",
    "visio.export_mermaid",
    "visio.render",
    "word.create",
    "excel.create",
    "ppt.create",
)
_NO_DELIVERY_TURNS = 5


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
        if call.name in _WRITES:
            data["last_output_turn"] = turn
            data.pop("no_delivery_reviews", None)
            observations.clear()
    observations[key] = {"digest": digest, "count": prior.get("count", 0) + 1 if same else 1}


def _is_observation(name: str) -> bool:
    return name in _PROBES or name.startswith(_OBSERVATIONS)


def _without_observations(tools):
    if tools is None:
        return None
    kept = [spec for spec in tools if not _is_observation(spec["function"]["name"])]
    return kept or None


def review_focus(data, kind, turn, messages, tools, recorder):
    last = data.setdefault("last_evidence_turn", turn)
    last_output = data.setdefault("last_output_turn", turn)
    stalled_evidence = turn - last > 3
    verified = ready(data, kind)
    stalled_delivery = bool(kind) and not verified and turn - last_output >= _NO_DELIVERY_TURNS
    hints = []
    if kind == "visio":
        names = {
            spec["function"]["name"]
            for spec in tools or []
            if isinstance(spec, dict) and isinstance(spec.get("function"), dict)
        }
        if "visio.create_native_flow" in names or "visio.create_native_flow_pages" in names:
            hints.append(
                "已提供 Visio 原生工具：优先用 visio.create_native_flow（多页用 visio.create_native_flow_pages）"
                "生成原生泳道容器、动态连接线和自动布线。需要增量修改时用 visio.flow_patch，"
                "单节点/连线/泳道修改用 visio.node_delete / visio.edge_delete / visio.node_rename / visio.lane_*；"
                "多页增删改排序用 visio.page_add / visio.page_delete / visio.page_rename / "
                "visio.page_reorder / visio.page_duplicate，"
                "需要 PDF/PNG 时用 visio.export_pdf / visio.export_png；"
                "生成后用 visio.flow_read 回读、visio.flow_validate 校验、"
                "visio.check_overlap 检查重叠；不要手写 Open XML。"
            )
        elif "visio.create_flow" in names:
            hints.append(
                "已提供 visio.create_flow：传入 flow（lanes/nodes/edges）可生成带泳道、判断节点和回退分支的 VSDX。"
                "优先使用它，不要手写 Open XML；生成后用 visio.flow_read 回读、visio.flow_validate 校验、"
                "visio.check_overlap 检查重叠。"
                "仅使用实际提供的工具，不能从工具缺失推断权限被拒。"
            )
        else:
            hints.append(
                "内置 visio.create 按步骤生成基础线性 VSDX，不依赖 Visio 桌面界面或用户脚本执行权限。"
                "它不能直接表达泳道和条件分支。仅使用实际提供的工具，不能从工具缺失推断权限被拒。"
                "除非任务明确要求，不要反复探测 GUI、Python 或解包工作区。"
                "若已有文件仅为线性草稿且无可行的补全方式，交付草稿并说明缺失内容，不要声称已完成。"
            )
    if not (stalled_evidence or stalled_delivery or verified or hints):
        return messages, tools
    if verified:
        hints.append(
            "目标格式的文件已通过结构检查。立即按用户要求核对业务内容和待办，优先交付已有文件。"
            "不要把二进制文件当文本读取，不因可选预览失败而重做。明确说明未验证项。"
        )
        tools = [s for s in tools or [] if not s["function"]["name"].startswith(_PROBES)]
    if stalled_delivery:
        reviews = data.get("no_delivery_reviews", 0) + 1
        data["no_delivery_reviews"] = reviews
        recorder.event("task.no_delivery", iteration=turn, last_output=last_output, reviews=reviews)
        if reviews >= 3:
            hints.append("连续多轮没有产出文件。本轮停止调用工具，直接说明无法完成的具体阻塞，并交付已有成果。")
            tools = None
        else:
            hints.append(
                "连续多轮没有产出文件。本轮禁止继续读取或探查，必须直接创建或修改交付文件；若无法产出，明确说明阻塞。"
            )
            tools = _without_observations(tools)
    elif stalled_evidence:
        recorder.event("task.reassess", iteration=turn, last_evidence=last)
        hints.append(
            "连续多轮没有新证据。本轮停止调用工具，重新评估任务。列出已有成果、未完成项和具体阻塞，不得宣称未验证的成功。"
        )
        tools = None
    if messages and messages[0].get("role") == "system":
        messages = [{**messages[0], "content": messages[0]["content"] + "\n" + "\n".join(hints)}, *messages[1:]]
    return messages, tools or None
