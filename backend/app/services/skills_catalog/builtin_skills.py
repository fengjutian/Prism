"""内置技能（成品技能）：随代码发布的开箱即用技能。

和 SkillHub 市场的分工：

- 市场里的技能包是**用户/运维投放**的（`package_source="hub:<id>"`），能装能卸；
- 内置技能是**平台自带**的（`package_source="builtin:<name>"`），随代码发布，不进市场。

播种语义（刻意保守）：

- 同一个租户里同名技能已存在就**跳过**。用户可能改过正文、绑定过 Agent 或停用过它，
  播种不该把这些改动冲掉——「内置」不等于「每次启动都覆盖」。
- 内置技能**默认停用**（`enabled=false`）。这跟 Octop 的做法一致：
  office-documents 依赖执行器具备 Office 能力，由管理员在技能页启用后再绑到 Agent。
- 所有内置技能都登记到列表，运行前提在启用时检查。

资源文件（`scripts/` 之类）**不进数据库也不复制到产物目录**：它们由执行器镜像提供
（`docker/executor-office/Dockerfile` 把预览脚本 COPY 到 `/opt/oaos/office-documents/`），
技能正文里引用的就是那个路径。平台不持有它们的副本，也就不会有「副本过期」这回事。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError
from app.core.tenancy import current_tenant, reset_tenant, set_tenant
from app.models.entities import Skill, ToolDefinition
from app.services.agents.collaboration.subagents import ensure_spawn_batch_tool, ensure_spawn_tool
from app.services.browser.tools import ensure_browser_tools
from app.services.git.repositories import git_enabled
from app.services.knowledge_base.knowledge import ensure_knowledge_tool
from app.services.memory_store.tools import ensure_memory_tools
from app.services.skills_catalog.skill_import import parse_skill_markdown
from app.services.skills_catalog.skill_paths import render_skill_paths
from app.services.tooling.builtin import scoped
from app.services.tooling.builtin.agents import ensure_access_tool, ensure_agent_list_tool
from app.services.tooling.builtin.ask_user import ensure_ask_user_tool
from app.services.tooling.builtin.computer import ensure_computer_tools
from app.services.tooling.builtin.cron import ensure_cron_tools
from app.services.tooling.builtin.current_time import ensure_current_time_tool
from app.services.tooling.builtin.delivery import ensure_deliver_tool
from app.services.tooling.builtin.git import ensure_git_tools
from app.services.tooling.builtin.installed_software import ensure_installed_software_tool
from app.services.tooling.builtin.media import ensure_media_tools
from app.services.tooling.builtin.media_audio import ensure_media_audio_tools
from app.services.tooling.builtin.media_video import ensure_media_video_tools
from app.services.tooling.builtin.skills import ensure_skill_tools
from app.services.tooling.builtin.todos import ensure_todo_tool
from app.services.tooling.builtin.video import ensure_video_tools
from app.services.tooling.builtin.voice import ensure_voice_tools
from app.services.tooling.builtin.web import ensure_web_tools
from app.services.tooling.office.shared.execution import ensure_office_exec_tool, office_exec_enabled
from app.services.tooling.workspace import actions as workspace_actions
from app.services.tooling.workspace import project_shell
from app.services.tooling.workspace.directory_tree import ensure_local_directory_tree_tools
from app.services.tooling.workspace.local_directory import ensure_local_directory_tool
from app.services.tooling.workspace.managed import ensure_managed_tools

logger = logging.getLogger(__name__)

BUILTIN_SKILLS_ROOT = Path(__file__).resolve().parents[2] / "builtin_skills"
SKILL_FILE_NAME = "SKILL.md"

# 内置技能 → 启用所需的后端配置。
# - office-documents：需要执行器具备 Office 能力镜像；
# - skill-manager：需要技能管理工具已注册——给模型一段指令、
#   却让它去调不存在的工具，只会让它反复尝试一个没有的工具。
BUILTIN_REQUIREMENTS: dict[str, str] = {
    "office-documents": "executor_office_image",
    # 两份任务型技能都建立在 Office 模板与 office.exec 之上：没有镜像时
    # 技能正文会让模型去找 /opt/oaos/templates 下一个不存在的文件。
    "document-authoring": "executor_office_image",
    "deck-authoring": "executor_office_image",
    # 调研的结果要落成 docx/xlsx 交付，所以同样依赖 Office 镜像；
    # 检索工具另有自己的门控（WEB_SEARCH_PROVIDER），不在这里表达。
    "market-research": "executor_office_image",
    # 图表渲染器由同一个镜像提供（matplotlib 通过 --build-arg CHARTS=on 装）；
    # 没开也能启用，技能正文会先跑 --check 并在缺依赖时如实报告。
    "chart-authoring": "executor_office_image",
    "skill-manager": "skill_manager_tools_enabled",
    "git": "git_repository_roots",
}


@dataclass(frozen=True)
class BuiltinSkill:
    """一个内置技能的定义。"""

    name: str
    description: str
    instructions: str
    directory: Path


def builtin_skills_root() -> Path:
    return BUILTIN_SKILLS_ROOT


def discover_builtin_skills() -> list[BuiltinSkill]:
    """扫描内置技能目录。

    单个技能文件坏了就跳过，不影响其它技能——内置技能不能因为一个笔误让整个平台起不来。
    """
    root = builtin_skills_root()
    if not root.is_dir():
        return []

    found: list[BuiltinSkill] = []
    for directory in sorted(root.iterdir()):
        if not directory.is_dir():
            continue
        skill_file = directory / SKILL_FILE_NAME
        if not skill_file.is_file():
            continue
        try:
            create = parse_skill_markdown(render_skill_paths(skill_file.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError, AppError) as exc:
            logger.warning(
                "内置技能文件无效，已跳过",
                extra={"fields": {"directory": directory.name, "reason": str(exc)}},
            )
            continue
        found.append(
            BuiltinSkill(
                name=create.name,
                description=create.description,
                instructions=create.instructions,
                directory=directory,
            )
        )
    return found


def builtin_requirement_met(name: str) -> bool:
    """启用前提是否满足。"""
    setting_name = BUILTIN_REQUIREMENTS.get(name)
    if setting_name is None:
        return True
    if setting_name == "executor_office_image":
        return office_exec_enabled()
    if setting_name == "skill_manager_tools_enabled":
        return bool(getattr(settings, setting_name, False))
    if setting_name == "git_repository_roots":
        # 范围可能来自 `.env`，也可能来自界面上配的那份，两者取并集。
        return git_enabled()
    return bool(str(getattr(settings, setting_name, "") or "").strip())


def ensure_builtin_skills(db: Session) -> list[str]:
    """把缺失的内置技能播种到**当前租户**，返回新建的技能名列表。

    幂等：已经在的技能一律跳过，不覆盖用户改过的正文。
    """
    seeded: list[str] = []
    for builtin in discover_builtin_skills():
        if db.scalar(select(Skill).where(Skill.name == builtin.name)) is not None:
            continue
        db.add(
            Skill(
                name=builtin.name,
                description=builtin.description,
                instructions=builtin.instructions,
                # 默认停用：依赖执行器具备 Office 能力，由管理员显式启用。
                enabled=False,
                package_source=f"builtin:{builtin.name}",
            )
        )
        seeded.append(builtin.name)

    if seeded:
        db.flush()
        logger.info(
            "已播种内置技能",
            extra={"fields": {"skills": sorted(seeded), "tenant": current_tenant()}},
        )
    return seeded


def ensure_shell_exec_tool(db: Session) -> None:
    if db.scalar(select(ToolDefinition.id).where(ToolDefinition.name == "shell.exec")):
        return
    db.add(
        ToolDefinition(
            name="shell.exec",
            description="在一次性隔离容器中使用 sh 执行命令并返回输出。需要启用执行器并授权。"
            "容器不挂载宿主项目目录；不要用此工具启动常驻预览服务。",
            input_schema={
                "type": "object",
                "properties": {"command": {"type": "string", "minLength": 1}},
                "required": ["command"],
                "additionalProperties": False,
            },
            execution_type="executor",
            enabled=True,
            read_only=False,
            config={"runtime": "shell"},
        )
    )
    db.flush()


def ensure_builtin_capabilities(db: Session, tenant_id: str | None = None) -> list[str]:
    """把平台内置能力（`office.exec` 工具 + 内置技能）播种到某个租户。

    `tenant_id` 为空表示当前租户。跨租户播种时**必须切上下文**：
    内置技能与工具都是租户作用域的行，「是否已存在」的查询与写入都得落在同一个租户，
    否则会查到创建者的租户去、把行写错地方。
    """
    token = set_tenant(tenant_id) if tenant_id else None
    try:
        ensure_shell_exec_tool(db)
        project_shell.register(db)
        scoped.register(db)
        workspace_actions.register(
            db,
            [
                workspace_actions.COMPARE,
                "desktop.backend_status",
                workspace_actions.EXPLAIN_STOP,
                workspace_actions.TIMELINE,
                workspace_actions.RUN_COMPARE,
                workspace_actions.COMPARE_TOOLS,
            ],
        )
        ensure_office_exec_tool(db)
        # 技能管理工具是执行能力，默认不注册（见 skill_manager_tools_enabled）。
        if settings.skill_manager_tools_enabled:
            ensure_skill_tools(db)
        # git 工具同样按配置门控：没有划定仓库范围就不注册。
        ensure_git_tools(db)
        # 浏览器工具按 BROWSER_ENABLED 门控；注册了也不等于能用（策略仍 deny-by-default）。
        ensure_browser_tools(db)
        ensure_local_directory_tool(db)
        ensure_managed_tools(db)
        # 只读树工具（ls / glob / grep）与本地目录同一道门控。
        ensure_local_directory_tree_tools(db)
        ensure_memory_tools(db)
        # 联网工具：web_fetch 默认可用；web_search 需配置搜索服务后才注册。
        ensure_web_tools(db)
        # 生成式图片：只有配置了图片 provider 才注册。
        ensure_media_tools(db)
        # 生成式音频：配置了音频 provider 才注册。
        ensure_media_audio_tools(db)
        # 生成式视频：配置了视频 provider 才注册（generate + status）。
        ensure_media_video_tools(db)
        # 语音转写：配置了 STT provider 才注册。
        ensure_voice_tools(db)
        # 幻灯片视频：后端能力，缺少 ffmpeg 时调用会明确报错。
        ensure_video_tools(db)
        # 时间工具：每次都该有，且星期由平台算好（移植自 octop-harness）。
        ensure_current_time_tool(db)
        # 本机已安装软件清单：只读主机信息，是否可调用仍由策略决定。
        ensure_installed_software_tool(db)
        # 待办清单与产物交付：两者都不依赖外部配置。
        ensure_todo_tool(db)
        ensure_deliver_tool(db)
        # 列 Agent：spawn_subagent 的前置信息，否则模型只能猜 id。
        ensure_agent_list_tool(db)
        ensure_access_tool(db)
        # 派活工具本身：注册只是让它可见，能不能用仍由策略决定（deny-by-default）。
        ensure_spawn_tool(db)
        ensure_spawn_batch_tool(db)
        # 知识库检索：只有已经有库的租户才注册，没库的注册了也只会白调。
        ensure_knowledge_tool(db)
        # 定时任务工具：list 默认放行；写操作需要管理员显式授权。
        ensure_cron_tools(db)
        # 提问工具：每次调用都会暂停等人工回答（requires_approval）。
        ensure_ask_user_tool(db)
        # 电脑操作工具：默认总开关关闭，此时一个都不注册（函数内部自己判）。
        ensure_computer_tools(db)
        return ensure_builtin_skills(db)
    finally:
        if token is not None:
            reset_tenant(token)
