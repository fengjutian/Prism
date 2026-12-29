"""`office.exec`：平台内置的 Office 文档执行器工具。

它和 `artifact.read` 一样是**平台能力**（模型看得见的前提是它在该租户的工具注册表里），
但和 `artifact.read` 不同的是：它是一条「模型给命令、容器里执行」的通道，
**必须由运维显式开启**——配了 `EXECUTOR_OFFICE_IMAGE` 才注册。

默认不给是有意的：本平台的执行能力一贯是「注册工具 = 获得执行能力」，
由有 `write:tools` 权限的人来开。平台自带一个任意命令执行入口，等于替所有人默认开了一个。

镜像里要有什么由 `docker/executor-office/Dockerfile` 提供：

- `python-docx` / `openpyxl` / `python-pptx`：读写 Word、Excel、PowerPoint；
- LibreOffice（`soffice`）+ Poppler（`pdftoppm`）：页面预览；
- 预览脚本 `/opt/oaos/office-documents/render.py`（移植自 Octop，见
  `docs/features/tools/office-documents-skill.md`）。

技能正文（`backend/app/builtin_skills/office-documents/SKILL.md`）引用的就是这个路径。
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.entities import ToolDefinition

logger = logging.getLogger(__name__)

OFFICE_EXEC_TOOL_NAME = "office.exec"

# 预览脚本在镜像里的位置（由 Dockerfile COPY 进去）。
OFFICE_RENDER_SCRIPT = "/opt/oaos/office-documents/render.py"

# 输入挂载：模型把**上一轮产物的 id** 放在这些参数里，
# 平台只认本租户登记过的产物，且一律只读挂载。
# `png_id` 是为图表留的：图表用 `render_chart.py` 渲染成 PNG 之后，
# 再由 office.exec 把这张图插进 docx / pptx（图表本身不进执行器）。
OFFICE_INPUTS = (
    {"argument": "docx_id", "target": "input/document.docx", "required": False},
    {"argument": "xlsx_id", "target": "input/workbook.xlsx", "required": False},
    {"argument": "pptx_id", "target": "input/deck.pptx", "required": False},
    {"argument": "png_id", "target": "input/chart.png", "required": False},
    # 技能包自定义模板：值形如 "skill_name:templates/deck.pptx"，只允许 Agent 已绑定的技能。
    {
        "argument": "docx_template",
        "target": "input/document-template.docx",
        "required": False,
        "source": "skill",
    },
    {
        "argument": "pptx_template",
        "target": "input/deck-template.pptx",
        "required": False,
        "source": "skill",
    },
)

OFFICE_EXEC_DESCRIPTION = (
    "在 Office 能力镜像里执行 shell 命令，用于生成、修改、校验 Word/Excel/PowerPoint 文件。"
    "工作目录是 /workspace（根文件系统只读），成品写进 /workspace/output/ 就会被收集成产物交付给用户。"
    "可选参数 docx_id / xlsx_id / pptx_id / png_id：既有产物的 id，会只读挂载到"
    " /workspace/input/document.docx、/workspace/input/workbook.xlsx、"
    " /workspace/input/deck.pptx、/workspace/input/chart.png。"
    "docx_template / pptx_template 可传 skill_name:templates/xxx 形式的技能包自定义模板。"
)

OFFICE_EXEC_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "command": {
            "type": "string",
            "description": (
                "要在容器里执行的 shell 命令。"
                "写脚本用 heredoc 落到 /workspace 再执行；成品写进 /workspace/output/。"
            ),
        },
        "docx_id": {
            "type": "string",
            "description": "可选：Word 产物的 id，只读挂载到 /workspace/input/document.docx",
        },
        "xlsx_id": {
            "type": "string",
            "description": "可选：Excel 产物的 id，只读挂载到 /workspace/input/workbook.xlsx",
        },
        "pptx_id": {
            "type": "string",
            "description": "可选：PowerPoint 产物的 id，只读挂载到 /workspace/input/deck.pptx",
        },
        "png_id": {
            "type": "string",
            "description": "可选：图片产物的 id（如渲染好的图表），只读挂载到 /workspace/input/chart.png",
        },
        "docx_template": {
            "type": "string",
            "description": (
                "可选：技能包自定义 Word 模板，格式 skill_name:templates/xxx.docx，"
                "只读挂载到 input/document-template.docx"
            ),
        },
        "pptx_template": {
            "type": "string",
            "description": (
                "可选：技能包自定义 PPT 模板，格式 skill_name:templates/xxx.pptx，"
                "只读挂载到 input/deck-template.pptx"
            ),
        },
    },
    "required": ["command"],
    "additionalProperties": False,
}


def office_image() -> str:
    """运维配置的 Office 能力镜像；没配就是没开启。"""
    return (settings.executor_office_image or "").strip()


def office_exec_enabled() -> bool:
    """是否开启内置 Office 能力。"""
    return bool(office_image())


def ensure_office_exec_tool(db: Session) -> None:
    """确保 `office.exec` 在**当前租户**的工具注册表里。

    没配 `EXECUTOR_OFFICE_IMAGE` 就什么都不做——工具必须跑在有 Office 依赖的镜像里，
    用默认镜像注册它只会让模型反复撞「soffice not found」。

    已存在就不动：管理员显式停用它（enabled=false）时不该被重新建回来。
    用 savepoint 包住插入：并发首次调用时唯一约束冲突不会毁掉外层事务。
    """
    image = office_image()
    if not image:
        return

    existing = db.scalar(select(ToolDefinition).where(ToolDefinition.name == OFFICE_EXEC_TOOL_NAME))
    if existing is not None:
        return

    try:
        with db.begin_nested():
            db.add(
                ToolDefinition(
                    name=OFFICE_EXEC_TOOL_NAME,
                    description=OFFICE_EXEC_DESCRIPTION,
                    input_schema=OFFICE_EXEC_SCHEMA,
                    execution_type="executor",
                    enabled=True,
                    # 会执行命令、写文件：不是只读工具。
                    read_only=False,
                    # 工具自身的超时只是上限，真正生效的是 EXECUTOR_TIMEOUT_SECONDS。
                    # LibreOffice 转 PDF 慢，默认 30s 一定不够，运维需要调大全局值。
                    timeout_seconds=300.0,
                    config={
                        "runtime": "shell",
                        "image": image,
                        "inputs": [dict(item) for item in OFFICE_INPUTS],
                    },
                )
            )
    except IntegrityError:
        # 并发下另一个请求已经建好了，这里直接用现成的
        logger.debug("office.exec already registered by another request")
