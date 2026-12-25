"""Built-in templates for research and quality checks."""

from __future__ import annotations

from typing import Any

from app.workflows.quality_templates import QUALITY_TEMPLATES


def research_workflow_spec() -> dict[str, Any]:
    angles = [
        "市场规模与增长趋势",
        "主要竞争者与份额",
        "客户画像与需求",
        "产品与定价",
        "渠道与获客",
        "风险与政策",
    ]
    nodes: list[dict[str, Any]] = [
        {
            "id": f"research_{index}",
            "kind": "agent",
            "agent": "{{input.researcher_agent}}",
            "prompt": (
                f"你负责调研「{{{{input.topic}}}}」的第 {index} 路：{angle}。"
                "用 web_search / web_fetch 检索，记录来源、抓取时间与关键证据；"
                "结论必须能回到来源。"
            ),
        }
        for index, angle in enumerate(angles, start=1)
    ]
    nodes.append(
        {
            "id": "merge",
            "kind": "agent",
            "agent": "{{input.analyst_agent}}",
            "prompt": (
                "汇总以下六路调研结果，列出共识、冲突与未验证假设：\n"
                + "\n".join(f"{index}) {{{{research_{index}.text}}}}" for index in range(1, 7))
            ),
        }
    )
    nodes.extend(
        [
            {
                "id": "approve",
                "kind": "approval",
                "ask": "确认调研结论与证据表后继续成文？",
            },
            {
                "id": "write",
                "kind": "agent",
                "agent": "{{input.writer_agent}}",
                "prompt": (
                    "基于已确认的调研结论，写出 report.md、summary.md、methodology.md 与 evidence.json，"
                    "保留可回源的证据与引用。"
                ),
            },
            {
                "id": "render",
                "kind": "agent",
                "agent": "{{input.writer_agent}}",
                "prompt": (
                    "用 office.exec 调用 render_research_bundle.py，把 report.md、summary.md、"
                    "methodology.md、evidence.json 渲染成交付四件套并交付。"
                ),
            },
        ]
    )
    edges = [{"from": f"research_{index}", "to": "merge"} for index in range(1, 7)]
    edges.extend(
        [
            {"from": "merge", "to": "approve"},
            {"from": "approve", "to": "write"},
            {"from": "write", "to": "render"},
        ]
    )
    return {
        "name": "市场调研流水线",
        "nodes": nodes,
        "edges": edges,
        "output": {"result": "{{render.text}}"},
    }


TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "market-research",
        "name": "市场调研流水线",
        "description": (
            "6 路并发检索 → 汇聚 → 审批 → 成文 → 渲染；"
            "需要在运行输入里指定 researcher_agent / analyst_agent / writer_agent。"
        ),
        "parameters": ["topic", "researcher_agent", "analyst_agent", "writer_agent"],
        "spec": research_workflow_spec(),
    },
    *QUALITY_TEMPLATES,
]

__all__ = ["TEMPLATES", "research_workflow_spec"]
