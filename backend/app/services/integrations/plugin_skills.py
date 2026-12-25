"""kind=skill 的插件：把插件里的 SKILL.md 导进当前租户的技能库。

为什么不是「安装即生效」：技能是**租户内容**，装插件是**宿主动作**（平台超管）。
两者权限级别不同（见 `plugin_market.py`），所以技能必须由租户管理员显式导入，
导入后的技能和手工建的技能完全一样——可编辑、可停用、可挂到 Agent 上。

导入出来的技能默认 ``enabled=False``，与内置技能一致：技能会进 system prompt，
不该在管理员还没读过内容时就悄悄改变所有引用它的 Agent 的行为。
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.models.entities import Skill
from app.services.integrations.plugins import find_plugin
from app.services.plugins.discovery import find_package
from app.services.skills_catalog.skill_import import parse_skill_markdown

logger = logging.getLogger(__name__)

# SKILL.md 是提示词，不是数据集；超过这个字节数多半是打包时把别的东西带进来了。
MAX_SKILL_FILE_BYTES = 64 * 1024


def plugin_skill_source(plugin_name: str) -> str:
    """技能行上的来源标记，用来区分「这个技能归哪个插件管」。"""
    return f"plugin:{plugin_name}"


def import_plugin_skills(db: Session, plugin_name: str) -> list[str]:
    """把插件的全部技能导入当前租户，返回技能名。

    - 同名技能已经由**同一个插件**导入过 → 覆盖内容（插件升级后技能也跟着更新）；
    - 同名技能来自别处（手工建的、别的插件）→ 409，不覆盖别人的内容。
    """
    spec = find_plugin(plugin_name)
    if spec is not None:
        if spec.kind != "skill":
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"插件 {plugin_name} 的 kind 是 {spec.kind}，不是 skill",
                status_code=422,
            )
        directory = spec.directory
        skill_path = "skills"
        skill_names = spec.skill_names
    else:
        package = find_package(plugin_name)
        if package is None:
            raise AppError(ErrorCode.NOT_FOUND, f"插件 {plugin_name} 不在插件目录里", status_code=404)
        if package.legacy or not package.skill_names:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"插件 {plugin_name} 没有可导入的技能组件",
                status_code=422,
            )
        directory = package.directory
        skill_path = package.skill_path
        skill_names = package.skill_names

    source = plugin_skill_source(plugin_name)
    imported: list[str] = []
    for directory_name in skill_names:
        path = directory / skill_path / directory_name / "SKILL.md"
        try:
            if path.stat().st_size > MAX_SKILL_FILE_BYTES:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    f"技能文件过大（>{MAX_SKILL_FILE_BYTES} 字节）：{directory_name}",
                    status_code=422,
                )
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"技能文件读不出来：{directory_name}",
                status_code=422,
            ) from exc

        parsed = parse_skill_markdown(text)
        existing = db.scalar(select(Skill).where(Skill.name == parsed.name))
        if existing is None:
            db.add(
                Skill(
                    name=parsed.name,
                    description=parsed.description,
                    instructions=parsed.instructions,
                    enabled=False,
                    package_source=source,
                )
            )
            imported.append(parsed.name)
            continue

        if existing.package_source != source:
            raise AppError(
                ErrorCode.CONFLICT,
                f"技能 {parsed.name} 已经存在且不是这个插件导入的，未覆盖",
                status_code=409,
            )
        existing.description = parsed.description
        existing.instructions = parsed.instructions
        imported.append(parsed.name)

    db.commit()
    logger.info(
        "已从插件导入技能",
        extra={"fields": {"plugin": plugin_name, "skills": imported}},
    )
    return imported
