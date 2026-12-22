#!/usr/bin/env python3
"""把调研的证据表（evidence.json）渲染成 xlsx。

为什么不让模型自己写 openpyxl：

- 证据表是调研报告**唯一**的事实来源，列名、状态枚举、链接必须是固定的，
  否则这一轮是 `source_url`、下一轮变成 `链接`，报告里的 `[e-003]` 就对不上了；
- 状态着色、冻结表头、列宽、超链接这些细节模型每次都写得不一样，
  而这些恰恰决定这张表**能不能被人真的拿去核对**；
- 规格可校验：缺 `id` / 缺 `source_url` 的条目在渲染前就报错，不会产出一张"看起来很全"的表。

用法：

    python3 render_evidence.py --check
    python3 render_evidence.py evidence.json /workspace/output/evidence.xlsx

evidence.json 的顶层结构（与 `market-research` 技能一致）：

    {
      "question": "2026 年国内 AI Agent 平台市场",
      "as_of": "2026-12-06T16:00:00+08:00",
      "items": [
        {"id": "e-001", "question_id": "q1", "claim": "…", "quote": "…",
         "source_url": "https://…", "source_title": "…", "published_at": "2026-06-01",
         "fetched_at": "2026-12-06T15:42:11+08:00", "confidence": "medium",
         "status": "single_source", "corroborated_by": []}
      ]
    }

退出码：0 成功；1 缺依赖；2 规格不合法。
"""

from __future__ import annotations

import argparse
import json
import sys
from functools import partial
from importlib import import_module
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

_load_openpyxl = partial(import_module, "openpyxl")


COLUMNS = (
    ("id", "证据编号", 10),
    ("question_id", "子问题", 10),
    ("claim", "结论", 44),
    ("quote", "原文摘录", 52),
    ("source_url", "来源链接", 40),
    ("source_title", "来源标题", 30),
    ("published_at", "页面日期", 12),
    ("fetched_at", "抓取时间", 22),
    ("confidence", "可信度", 10),
    ("status", "状态", 14),
    ("corroborated_by", "交叉来源", 16),
)

STATUSES = ("verified", "single_source", "conflict", "unverified")
CONFIDENCES = ("high", "medium", "low")

# 状态 → 填充色：一眼能看出哪些结论不能直接用。
STATUS_FILLS = {
    "verified": "E7F6EC",
    "single_source": "FFF6E0",
    "conflict": "FDE8E8",
    "unverified": "F1F2F4",
}

MAX_ITEMS = 2000


class EvidenceError(ValueError):
    """证据表不合法（退出码 2）。"""


def openpyxl_available() -> tuple[bool, str]:
    try:
        _load_openpyxl()
    except ImportError:
        return False, "openpyxl 未安装（pip install openpyxl）"
    return True, "openpyxl 可用"


def read_evidence(path: Path) -> dict:
    """读证据文件；utf-8-sig 兼容 Windows 导出带 BOM 的 JSON。"""
    return json.loads(path.read_text(encoding="utf-8-sig"))


def validate_evidence(payload: dict) -> dict:
    """校验并归一化。返回 {"question", "as_of", "items"}。"""
    if not isinstance(payload, dict):
        raise EvidenceError("证据文件必须是 JSON 对象")

    items = payload.get("items")
    if not isinstance(items, list) or not items:
        raise EvidenceError("items 不能为空：没有证据的调研应直接说明“未检索到”，不要交空表")
    if len(items) > MAX_ITEMS:
        raise EvidenceError(f"items 最多 {MAX_ITEMS} 条，收到 {len(items)} 条")

    seen: set[str] = set()
    normalized: list[dict] = []
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise EvidenceError(f"第 {index} 条不是对象")

        evidence_id = str(item.get("id") or "").strip()
        if not evidence_id:
            raise EvidenceError(f"第 {index} 条缺少 id（报告里要靠它引用）")
        if evidence_id in seen:
            raise EvidenceError(f"id 重复：{evidence_id}")
        seen.add(evidence_id)

        claim = str(item.get("claim") or "").strip()
        if not claim:
            raise EvidenceError(f"{evidence_id} 缺少 claim（这条结论是什么）")

        url = str(item.get("source_url") or "").strip()
        if not url:
            raise EvidenceError(f"{evidence_id} 缺少 source_url（没有来源的结论不许进表）")
        if not url.startswith(("http://", "https://")):
            raise EvidenceError(f"{evidence_id} 的 source_url 不是 http/https：{url}")

        status = str(item.get("status") or "unverified").strip()
        if status not in STATUSES:
            raise EvidenceError(f"{evidence_id} 的 status 必须是 {' / '.join(STATUSES)}，收到 {status!r}")

        confidence = str(item.get("confidence") or "low").strip()
        if confidence not in CONFIDENCES:
            raise EvidenceError(
                f"{evidence_id} 的 confidence 必须是 {' / '.join(CONFIDENCES)}，收到 {confidence!r}"
            )

        corroborated = item.get("corroborated_by") or []
        if not isinstance(corroborated, list):
            raise EvidenceError(f"{evidence_id} 的 corroborated_by 必须是数组")

        normalized.append(
            {
                "id": evidence_id,
                "question_id": str(item.get("question_id") or "").strip(),
                "claim": claim,
                "quote": str(item.get("quote") or "").strip(),
                "source_url": url,
                "source_title": str(item.get("source_title") or "").strip(),
                "published_at": str(item.get("published_at") or "").strip(),
                "fetched_at": str(item.get("fetched_at") or "").strip(),
                "confidence": confidence,
                "status": status,
                "corroborated_by": "、".join(str(value) for value in corroborated),
            }
        )

    return {
        "question": str(payload.get("question") or "").strip(),
        "as_of": str(payload.get("as_of") or "").strip(),
        "items": normalized,
    }


def render(evidence: dict, output_path: Path) -> Path:
    ok, detail = openpyxl_available()
    if not ok:
        raise RuntimeError(detail)

    data = validate_evidence(evidence)
    book = Workbook()
    sheet = book.active
    sheet.title = "证据表"

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1F4E79")
    for column_index, (_key, label, width) in enumerate(COLUMNS, start=1):
        cell = sheet.cell(row=1, column=column_index, value=label)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
        sheet.column_dimensions[get_column_letter(column_index)].width = width

    wrap = Alignment(vertical="top", wrap_text=True)
    for row_index, item in enumerate(data["items"], start=2):
        for column_index, (key, _label, _width) in enumerate(COLUMNS, start=1):
            cell = sheet.cell(row=row_index, column=column_index, value=item[key])
            cell.alignment = wrap
            if key == "source_url":
                cell.hyperlink = item[key]
                cell.font = Font(color="1F4E79", underline="single")
        status_cell = sheet.cell(row=row_index, column=len(COLUMNS) - 1)
        fill = STATUS_FILLS.get(item["status"])
        if fill:
            status_cell.fill = PatternFill("solid", fgColor=fill)

    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}{len(data['items']) + 1}"

    # 表头之上留一块元信息：这份表代表哪一天、回答什么问题。
    meta = book.create_sheet("说明", 0)
    meta["A1"] = "调研问题"
    meta["B1"] = data["question"]
    meta["A2"] = "信息截止"
    meta["B2"] = data["as_of"]
    meta["A3"] = "证据条数"
    meta["B3"] = len(data["items"])
    meta["A4"] = "状态口径"
    meta["B4"] = "verified=两个独立域名；single_source=单一来源；conflict=来源冲突；unverified=未核实"
    meta.column_dimensions["A"].width = 12
    meta.column_dimensions["B"].width = 92

    output_path.parent.mkdir(parents=True, exist_ok=True)
    book.save(output_path)
    return output_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把 evidence.json 渲染成 xlsx")
    parser.add_argument("evidence", nargs="?", help="证据 JSON 路径")
    parser.add_argument("output", nargs="?", help="输出 xlsx 路径")
    parser.add_argument("--check", action="store_true", help="只检查 openpyxl 是否可用")
    args = parser.parse_args(argv)

    if args.check:
        ok, detail = openpyxl_available()
        print(f"evidence {'available' if ok else 'unavailable'}: {detail}")
        return 0 if ok else 1

    if not args.evidence or not args.output:
        parser.error("需要证据路径与输出路径（或使用 --check）")

    try:
        payload = read_evidence(Path(args.evidence))
        validate_evidence(payload)
    except EvidenceError as exc:
        print(f"evidence invalid: {exc}")
        return 2
    except (OSError, json.JSONDecodeError) as exc:
        print(f"evidence unreadable: {exc}")
        return 2

    output = Path(args.output)
    if output.suffix.lower() != ".xlsx":
        print("output must end with .xlsx")
        return 2

    try:
        written = render(payload, output)
    except RuntimeError as exc:
        print(f"evidence unavailable: {exc}")
        return 1
    print(f"evidence: {written} ({written.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
