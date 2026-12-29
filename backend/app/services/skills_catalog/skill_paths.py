"""内置技能正文里的镜像路径占位符。

路径常量只写在服务端模块里，技能正文通过占位符引用；发现内置技能时统一渲染。
这样「技能正文 / 路径常量 / Dockerfile」三处由渲染结果联系，而不是靠人工同步
一份硬编码副本。
"""

from __future__ import annotations

from app.services.tooling.office.shared import charts, evidence, templates
from app.services.tooling.office.shared.execution import OFFICE_RENDER_SCRIPT

SKILL_PATH_TOKENS: dict[str, str] = {
    "{{CHART_RENDER_SCRIPT}}": charts.CHART_RENDER_SCRIPT,
    "{{DIAGRAM_RENDER_SCRIPT}}": charts.DIAGRAM_RENDER_SCRIPT,
    "{{ADD_CHART_SLIDE_SCRIPT}}": charts.ADD_CHART_SLIDE_SCRIPT,
    "{{ADD_PICTURE_SLIDE_SCRIPT}}": charts.ADD_PICTURE_SLIDE_SCRIPT,
    "{{EVIDENCE_RENDER_SCRIPT}}": evidence.EVIDENCE_RENDER_SCRIPT,
    "{{RESEARCH_BUNDLE_SCRIPT}}": evidence.RESEARCH_BUNDLE_SCRIPT,
    "{{OFFICE_TEMPLATES_ROOT}}": templates.OFFICE_TEMPLATES_ROOT,
    "{{DOCX_TEMPLATE_REPORT_PATH}}": templates.docx_template_path("report"),
    "{{DOCX_TEMPLATE_PROPOSAL_PATH}}": templates.docx_template_path("proposal"),
    "{{DOCX_TEMPLATE_WEEKLY_PATH}}": templates.docx_template_path("weekly"),
    "{{DOCX_TEMPLATE_MINUTES_PATH}}": templates.docx_template_path("minutes"),
    "{{PPTX_TEMPLATE_CORP_16X9_PATH}}": templates.pptx_template_path("corp-16x9"),
    "{{TEMPLATE_BUILDER_SCRIPT}}": templates.TEMPLATE_BUILDER_SCRIPT,
    "{{DECK_INSPECTION_SCRIPT}}": templates.DECK_INSPECTION_SCRIPT,
    "{{DECK_DESIGN_SCRIPT}}": templates.DECK_DESIGN_SCRIPT,
    "{{OFFICE_RENDER_SCRIPT}}": OFFICE_RENDER_SCRIPT,
}


def render_skill_paths(text: str) -> str:
    """把技能正文中的路径占位符替换为镜像内真实路径。"""
    for token, path in SKILL_PATH_TOKENS.items():
        text = text.replace(token, path)
    return text
