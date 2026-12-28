"""Convert simple external flow descriptions into Prism flow dictionaries."""

from __future__ import annotations

import csv
import io
import json
import re

from defusedxml.ElementTree import fromstring


def import_json(data: bytes) -> list[dict]:
    try:
        payload = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("JSON 格式无效") from exc
    if isinstance(payload, list):
        pages = payload
    elif isinstance(payload, dict) and isinstance(payload.get("pages"), list):
        pages = payload["pages"]
    elif isinstance(payload, dict):
        pages = [payload]
    else:
        raise ValueError("JSON 根节点必须是对象或数组")
    if not pages or not all(isinstance(page, dict) for page in pages):
        raise ValueError("JSON 中没有有效的流程对象")
    return pages


def import_csv(data: bytes) -> dict:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("CSV 必须是 UTF-8 编码") from exc
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV 缺少表头")
    lanes: list[str] = []
    nodes: list[dict] = []
    edges: list[dict] = []
    title = ""
    for raw in reader:
        row = {
            str(key).strip().lower(): (value or "").strip()
            for key, value in raw.items()
            if key is not None
        }
        if not any(row.values()):
            continue
        title = title or row.get("title", "")
        row_type = row.get("type", "").lower()
        is_edge = row_type == "edge" or (
            row.get("from") and row.get("to") and not (row.get("id") and row.get("text"))
        )
        if is_edge:
            if not row.get("from") or not row.get("to"):
                raise ValueError("CSV 连线行缺少 from 或 to")
            edge = {"from": row["from"], "to": row["to"]}
            if row.get("label"):
                edge["label"] = row["label"]
            if row.get("alt"):
                edge["alt"] = row["alt"]
            edges.append(edge)
            continue
        if not row.get("id") or not row.get("text"):
            raise ValueError("CSV 节点行缺少 id 或 text")
        lane_name = row.get("lane") or "默认"
        if lane_name not in lanes:
            lanes.append(lane_name)
        node = {
            "id": row["id"],
            "text": row["text"],
            "lane": lanes.index(lane_name) + 1,
            "kind": row.get("kind") or "task",
        }
        if row.get("alt"):
            node["alt"] = row["alt"]
        nodes.append(node)
    if not nodes:
        raise ValueError("CSV 中没有节点")
    flow = {"lanes": lanes or ["默认"], "nodes": nodes, "edges": edges}
    if title:
        flow["title"] = title
    return flow


def _clean_mermaid_label(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in {'"', "'"}:
        text = text[1:-1]
    return text.replace("<br/>", "\n").replace("<br>", "\n").strip()


def _mermaid_kind(text: str, shape: str | None) -> str:
    if shape == "decision":
        return "decision"
    lowered = text.lower()
    if "开始" in text or "start" in lowered:
        return "start"
    if "结束" in text or "end" in lowered:
        return "end"
    return "task"


def _mermaid_node(token: str):
    token = token.strip().rstrip(";").strip()
    match = re.match(r"^([A-Za-z0-9_][A-Za-z0-9_\-]*)(.*)$", token, re.S)
    if not match:
        return None
    node_id, rest = match.group(1), match.group(2).strip()
    if not rest:
        return node_id, node_id, None, False
    if rest.startswith("([") and rest.endswith("])"):
        text, shape = rest[2:-2], "stadium"
    elif rest.startswith("((") and rest.endswith("))"):
        text, shape = rest[2:-2], "circle"
    elif rest.startswith("{") and rest.endswith("}"):
        text, shape = rest[1:-1], "decision"
    elif rest.startswith("[") and rest.endswith("]"):
        text, shape = rest[1:-1], "rect"
    elif rest.startswith("(") and rest.endswith(")"):
        text, shape = rest[1:-1], "round"
    elif rest.startswith(">") and rest.endswith("]"):
        text, shape = rest[1:-1], "asymmetric"
    else:
        return node_id, node_id, None, False
    text = _clean_mermaid_label(text)
    return node_id, text, _mermaid_kind(text, shape), True


def _mermaid_subgraph_title(line: str) -> str:
    content = line[len("subgraph") :].strip()
    if "[" in content and content.endswith("]"):
        return _clean_mermaid_label(content[content.find("[") + 1 : -1])
    if "(" in content and content.endswith(")"):
        return _clean_mermaid_label(content[content.find("(") + 1 : -1])
    return _clean_mermaid_label(content)


def import_mermaid(data: bytes) -> dict:
    try:
        lines = data.decode("utf-8-sig").splitlines()
    except UnicodeDecodeError as exc:
        raise ValueError("Mermaid 必须是 UTF-8 编码") from exc
    lanes: list[str] = []
    nodes: list[dict] = []
    by_id: dict[str, dict] = {}
    edges: list[dict] = []
    stack: list[str] = []

    def ensure_lane(name: str | None) -> int:
        lane_name = (name or "默认").strip() or "默认"
        if lane_name not in lanes:
            lanes.append(lane_name)
        return lanes.index(lane_name) + 1

    def add_node(token: str, lane_name: str | None):
        parts = _mermaid_node(token)
        if parts is None:
            return None
        node_id, text, kind, explicit = parts
        if node_id not in by_id:
            node = {
                "id": node_id,
                "text": text,
                "lane": ensure_lane(lane_name),
                "kind": kind or "task",
            }
            by_id[node_id] = node
            nodes.append(node)
        else:
            node = by_id[node_id]
            if explicit:
                node["text"] = text
                node["kind"] = kind or "task"
                if lane_name is not None:
                    node["lane"] = ensure_lane(lane_name)
        return node_id

    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("%%") or line.startswith(("flowchart", "graph", "direction")):
            continue
        if line.startswith("subgraph"):
            title = _mermaid_subgraph_title(line)
            stack.append(title)
            ensure_lane(title)
            continue
        if line == "end":
            if stack:
                stack.pop()
            continue
        if line.startswith(("classDef ", "class ", "style ", "linkStyle ", "click ")):
            continue
        match = re.match(
            r"^(.+?)\s*(-\.->|==>|-->|===|---)\s*(?:\|([^|]*)\|\s*)?(.+)$",
            line,
        )
        if match:
            left, _, label, right = match.groups()
            lane_name = stack[-1] if stack else None
            source = add_node(left, lane_name)
            target = add_node(right, lane_name)
            if source and target:
                edge = {"from": source, "to": target}
                if label and _clean_mermaid_label(label):
                    edge["label"] = _clean_mermaid_label(label)
                edges.append(edge)
            continue
        add_node(line, stack[-1] if stack else None)
    if not nodes:
        raise ValueError("Mermaid 中没有节点")
    flow = {"title": "Mermaid 导入", "lanes": lanes or ["默认"], "nodes": nodes, "edges": edges}
    return flow


_BPMN_ELEMENTS = {
    "startEvent": "start",
    "endEvent": "end",
    "task": "task",
    "userTask": "task",
    "serviceTask": "task",
    "scriptTask": "task",
    "manualTask": "task",
    "sendTask": "task",
    "receiveTask": "task",
    "businessRuleTask": "task",
    "callActivity": "task",
    "subProcess": "task",
    "exclusiveGateway": "decision",
    "inclusiveGateway": "decision",
    "parallelGateway": "decision",
    "eventBasedGateway": "decision",
    "complexGateway": "decision",
    "intermediateCatchEvent": "task",
    "intermediateThrowEvent": "task",
    "boundaryEvent": "task",
}


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def import_bpmn(data: bytes) -> dict:
    try:
        root = fromstring(data)
    except Exception as exc:
        raise ValueError("BPMN XML 格式无效") from exc
    lanes: list[str] = []
    lane_members: dict[str, str] = {}
    for element in root.iter():
        if _local_name(element.tag) != "lane":
            continue
        lane_name = (element.get("name") or f"泳道{len(lanes) + 1}").strip()
        if lane_name not in lanes:
            lanes.append(lane_name)
        for child in element:
            if _local_name(child.tag) == "flowNodeRef" and child.text:
                lane_members[child.text.strip()] = lane_name
    nodes: list[dict] = []
    edges: list[dict] = []
    by_id: dict[str, dict] = {}
    title = ""
    for process in root.iter():
        if _local_name(process.tag) != "process":
            continue
        title = title or (process.get("name") or "").strip()
        for element in process.iter():
            tag = _local_name(element.tag)
            if tag == "sequenceFlow":
                source, target = element.get("sourceRef"), element.get("targetRef")
                if not source or not target:
                    continue
                edge = {"from": source, "to": target}
                if element.get("name"):
                    edge["label"] = element.get("name")
                edges.append(edge)
                continue
            kind = _BPMN_ELEMENTS.get(tag)
            if not kind:
                continue
            node_id = element.get("id")
            if not node_id or node_id in by_id:
                continue
            lane_name = lane_members.get(node_id)
            if lane_name is None:
                if not lanes:
                    lanes.append("默认")
                lane_name = "默认" if "默认" in lanes else lanes[0]
                if lane_name not in lanes:
                    lanes.append(lane_name)
            node = {
                "id": node_id,
                "text": element.get("name") or node_id,
                "lane": lanes.index(lane_name) + 1,
                "kind": kind,
            }
            by_id[node_id] = node
            nodes.append(node)
    if not nodes:
        raise ValueError("BPMN 中没有可识别的流程节点")
    flow = {"title": title or "BPMN 导入", "lanes": lanes or ["默认"], "nodes": nodes, "edges": edges}
    return flow
