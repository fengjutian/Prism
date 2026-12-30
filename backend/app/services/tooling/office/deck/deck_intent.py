"""Model-facing shortcuts. The gateway validates the expanded native contract."""

import json
import math
from copy import deepcopy

from app.services.tooling.office.deck import deck_ir


def model_contract(schema, *, compact=False):
    contract = deepcopy(schema)
    item = contract["properties"]["slides"]["items"]
    fields = item["properties"]
    if compact:
        fields.pop("elements", None)
        fields.pop("visual", None)
        fields.pop("layout", None)
    elif "layout" in fields:
        fields["layout"] = {"anyOf": [fields["layout"], {"enum": ["图表加结论", "chart", "flow", "流程图"]}]}
    fields.update(
        data={
            "type": "object",
            "minProperties": 2,
            "maxProperties": 24,
            "additionalProperties": {"type": "number"},
        },
        steps={"type": "array", "minItems": 2, "maxItems": 8, "items": {"type": "string", "maxLength": 80}},
        conclusion={"type": "string", "maxLength": 600},
    )
    if "type" in fields:
        fields["data"] = {
            "anyOf": [
                fields["data"],
                {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 100,
                    "items": {
                        "type": "object",
                        "minProperties": 2,
                        "maxProperties": 8,
                        "additionalProperties": deck_ir.CELL,
                    },
                },
            ]
        }
        fields["message"] = {"type": "string", "maxLength": 600}
    item["required"] = [key for key in item.get("required", []) if key != "text"]
    tip = "图表传 data（标签到数值的对象），流程传 steps（字符串数组），二选一。结论用 conclusion，普通页传 text。"
    if compact:
        tip += "只用简化结构或 blocks，不要传坐标、visual、elements 或 layout。"
    return contract, tip


def _invalid_deck_request(messages):
    for message in reversed(messages):
        if message.get("role") == "user":
            break
        if message.get("role") != "tool" or message.get("name") != "ppt.create_deck":
            continue
        try:
            result = json.loads(message.get("content") or "{}")
        except (ValueError, TypeError):
            return False
        error = result.get("error") if isinstance(result, dict) else None
        return isinstance(error, dict) and error.get("code") == "tool_arguments_invalid"
    return False


def routed_tools(tools, messages, capabilities):
    """Never mutate the shared request or narrow tools offered to the next candidate."""
    mode = getattr(capabilities, "ppt_schema", "auto")
    limit = getattr(capabilities, "max_input_tokens", None)
    if mode == "full" or (
        mode == "auto" and not (limit and limit <= 32768) and not _invalid_deck_request(messages)
    ):
        return tools
    for i, tool in enumerate(tools or []):
        fn = tool.get("function") or {}
        if fn.get("name") != "ppt.create_deck":
            continue
        schema = fn.get("parameters") or {}
        item = schema.get("properties", {}).get("slides", {}).get("items", {})
        if not {"data", "steps", "elements"} <= item.get("properties", {}).keys():
            continue
        params, tip = model_contract(schema, compact=True)
        result = list(tools)
        result[i] = {**tool, "function": {**fn, "description": tip, "parameters": params}}
        return result
    return tools


def compile_slide(slide):
    """Leave ambiguous or malformed input untouched so schema validation rejects it."""
    blocks = slide.get("blocks")
    if (
        "visual" in slide
        and "elements" not in slide
        and isinstance(blocks, list)
        and 1 <= len(blocks) <= 6
        and not any(k in slide for k in ("data", "steps", "conclusion"))
        and all(
            isinstance(b, dict)
            and b.keys() <= {"heading", "body"}
            and isinstance(b.get("body"), str)
            and 0 < len(b["body"]) <= 500
            and isinstance(b.get("heading", ""), str)
            and len(b.get("heading", "")) <= 60
            for b in blocks
        )
    ):
        caption = "\n".join(" ".join(filter(None, [b.get("heading"), b["body"]])) for b in blocks)
        if len(caption) <= 900:
            slide.pop("blocks")
            slide["elements"] = [
                {"kind": "visual", "visual": slide.pop("visual"), "box": [0.04, 0.22, 0.48, 0.68]},
                {"kind": "text", "text": caption, "box": [0.54, 0.22, 0.42, 0.68], "size": 18},
            ]
            slide.setdefault("text", "")
    if not ("data" in slide or "steps" in slide):
        return
    if any(k in slide for k in ("visual", "elements", "blocks")) or ("steps" in slide and "data" in slide):
        return
    if "data" in slide:
        values = slide["data"]
        if not isinstance(values, dict) or slide.get("layout") not in (None, "图表加结论", "chart"):
            return
        visual = {
            "kind": slide.get("type") if slide.get("type") in deck_ir.CHARTS else "auto",
            "categories": list(values),
            "series": [
                {
                    "name": slide.get("title", "")[:60] if isinstance(slide.get("title"), str) else "",
                    "values": list(values.values()),
                }
            ],
        }
    else:
        if slide.get("layout") not in (None, "flow", "流程图"):
            return
        visual = {"kind": "flow", "items": slide["steps"]}
    text, conclusion = slide.get("text", ""), slide.get("conclusion", "")
    if not isinstance(text, str) or not isinstance(conclusion, str):
        return
    caption = "\n".join(dict.fromkeys(t for t in (text, conclusion) if t))
    for k in ("layout", "steps", "data", "conclusion"):
        slide.pop(k, None)
    slide["text"] = ""
    if caption:
        slide["elements"] = [
            {"kind": "visual", "visual": visual, "box": [0.05, 0.21, 0.9, 0.48]},
            {"kind": "text", "text": caption, "box": [0.05, 0.72, 0.9, 0.21], "size": 18},
        ]
    else:
        slide["visual"] = visual


def preflight(slides):
    """Collect cross-field issues after type validation, without including source data."""
    issues = []
    for page, slide in enumerate(slides, 1):
        if not isinstance(slide, dict):
            continue
        keys = [k for k in ("elements", "visual", "blocks", "table") if k in slide]
        kind = slide.get("type")
        if "table" in slide:
            table = slide["table"]
            for n, row in enumerate(table["rows"]):
                if len(row) != len(table["columns"]):
                    issues.append((page, f"table.rows[{n}]", "length_mismatch"))
            if any(i > len(table["rows"]) for i in table.get("highlight_rows", [])):
                issues.append((page, "table.highlight_rows", "out_of_range"))
        elif kind == "table":
            issues.append((page, "table", "required"))
        if kind in deck_ir.COMPONENTS and kind != "table" and set(keys) - {"blocks"}:
            issues.append((page, "type", "mutually_exclusive"))
        if kind in deck_ir.COMPONENTS and kind != "table":
            count = len(slide.get("blocks", [])) or sum(
                bool(line.strip()) for line in slide.get("text", "").splitlines()
            )
            minimum, maximum = {"org_chart": (2, 6), "decision": (3, 3)}.get(kind, (1, 6))
            if not minimum <= count <= maximum:
                issues.append((page, "blocks" if "blocks" in slide else "text", "length_mismatch"))
        if kind in (*deck_ir.CHARTS, *deck_ir.GRAPHICS, "data_insight") and not set(keys) & {"visual", "elements"}:
            issues.append((page, "type", "missing_visual"))
        if len(keys) > 1:
            issues.append((page, "+".join(keys), "mutually_exclusive"))
        elements = slide.get("elements", [])
        if not isinstance(elements, list):
            continue
        for i, item in enumerate([slide, *elements]):
            if not isinstance(item, dict):
                continue
            visual = item.get("visual", {})
            if (
                not isinstance(visual, dict)
                or not isinstance(visual.get("series"), list)
                or not isinstance(visual.get("categories"), list)
            ):
                continue
            path = f"elements[{i - 1}]." if i else ""
            for j, series in enumerate(visual.get("series", [])):
                if not isinstance(series, dict) or not isinstance(series.get("values"), list):
                    continue
                nums = series["values"]
                if len(nums) != len(visual["categories"]):
                    issues.append((page, f"{path}visual.series[{j}].values", "category_count"))
                if any(isinstance(v, float) and not math.isfinite(v) for v in nums):
                    issues.append((page, f"{path}visual.series[{j}].values", "non_finite"))
    return issues
