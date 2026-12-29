"""Office 模板资产：镜像里那几份母版/模板的**唯一**契约。

模板文件不在仓库里，也不在数据库里，而是由
`docker/executor-office/templates/build_templates.py` 在**构建镜像时**生成，
COPY 到 `OFFICE_TEMPLATES_ROOT` 下。理由与内置技能的预览脚本一致：

- 二进制模板进 git 会变成"看不出改了什么"的黑盒，评审时没人愿意 diff 一个 .docx；
- 由脚本生成，模板就是**代码**：字体、字号、页边距、章节骨架都可在 PR 里评审；
- 平台不持有副本，也就不会有"镜像里的模板和仓库里的模板不一致"这回事。

技能正文（`backend/app/builtin_skills/{document-authoring,deck-authoring}/SKILL.md`）
引用的是这里的路径常量，测试会断言三处一致：本模块、技能正文、Dockerfile。
改动任何一处都要同时改另外两处。
"""

from __future__ import annotations

# 模板根目录（镜像内绝对路径）。
OFFICE_TEMPLATES_ROOT = "/opt/oaos/templates"

# Word 模板 id → 文件名。id 就是技能正文里让模型选的那个名字。
DOCX_TEMPLATE_FILES: dict[str, str] = {
    "report": "report.docx",
    "proposal": "proposal.docx",
    "weekly": "weekly.docx",
    "minutes": "minutes.docx",
}

# PowerPoint 母版 id → 文件名。
PPTX_TEMPLATE_FILES: dict[str, str] = {
    "corp-16x9": "corp-16x9.pptx",
}

# 构建脚本在镜像里的位置（Dockerfile COPY 的目标）。
TEMPLATE_BUILDER_SCRIPT = "/opt/oaos/office-templates/build_templates.py"
# 页面预算自检脚本（同样只由镜像提供）。
DECK_INSPECTION_SCRIPT = "/opt/oaos/office-templates/inspect_deck.py"
DECK_DESIGN_SCRIPT = "/opt/oaos/office-templates/design_deck.py"


def docx_template_path(template_id: str) -> str:
    """Word 模板的容器内路径。未知 id 抛 KeyError——拼路径不能悄悄拼错。"""
    return f"{OFFICE_TEMPLATES_ROOT}/docx/{DOCX_TEMPLATE_FILES[template_id]}"


def pptx_template_path(template_id: str) -> str:
    """PowerPoint 母版的容器内路径。"""
    return f"{OFFICE_TEMPLATES_ROOT}/pptx/{PPTX_TEMPLATE_FILES[template_id]}"


def docx_template_paths() -> dict[str, str]:
    """id → 路径，供技能正文生成清单与测试比对。"""
    return {key: docx_template_path(key) for key in DOCX_TEMPLATE_FILES}


def pptx_template_paths() -> dict[str, str]:
    return {key: pptx_template_path(key) for key in PPTX_TEMPLATE_FILES}
