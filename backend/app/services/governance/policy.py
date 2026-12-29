"""服务端策略引擎。

安全姿态是 **deny-by-default**：没有任何 allow 规则命中，就拒绝。
模型只能「提出」调用请求，永远不能给自己授权——授权完全由这里的规则决定。
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.tenancy import DEFAULT_TENANT, current_tenant
from app.models.entities import Agent, PolicyRule, ToolDefinition
from app.services.integrations.plugins import find_plugin
from app.services.tooling import developer_catalog, window_scope
from app.services.tooling.builtin import scoped
from app.services.tooling.builtin.cron import CRON_TOOL_NAMES
from app.services.tooling.builtin.git import GIT_TOOL_NAMES
from app.services.tooling.core.offload import DEFAULT_ALLOWED_TOOLS
from app.services.tooling.isolated_plugin import isolated_plugin_entry, offline_executor_available
from app.services.tooling.office.local import local_catalog
from app.services.tooling.text_plugins import supports_text_plugin
from app.services.tooling.workspace import desktop_shell, project_shell, shell, sqlite_tools
from app.services.tooling.workspace.directory_tree import TREE_TOOL_NAMES
from app.services.tooling.workspace.local_directory import (
    LOCAL_DIRECTORY_TOOLS,
    LOCAL_DIRECTORY_WRITE_TOOLS,
    local_directory_grant_key,
)

ALLOW = "allow"
DENY = "deny"
# 匹配任意工具名的通配规则。
ANY_TOOL = "*"
# 新工具沿用已有授权：管理员给旧工具加过 allow 规则，不应要求为同一能力的
# 新入口再补一条。显式针对新工具的规则仍优先。
LOCAL_TOOL_ALIASES = {
    "visio.create_flow": ("visio.create",),
    "visio.create_native_flow": ("visio.create",),
    "visio.create_native_flow_pages": ("visio.create",),
    "visio.flow_patch": ("visio.create",),
    "visio.import_json": ("visio.create",),
    "visio.import_csv": ("visio.create",),
    "visio.import_mermaid": ("visio.create",),
    "visio.import_bpmn": ("visio.create",),
    "visio.node_delete": ("visio.flow_patch", "visio.create"),
    "visio.edge_delete": ("visio.flow_patch", "visio.create"),
    "visio.node_rename": ("visio.flow_patch", "visio.create"),
    "visio.node_style": ("visio.flow_patch", "visio.create"),
    "visio.edge_style": ("visio.flow_patch", "visio.create"),
    "visio.node_move": ("visio.flow_patch", "visio.create"),
    "visio.auto_layout": ("visio.flow_patch", "visio.create"),
    "visio.align": ("visio.flow_patch", "visio.create"),
    "visio.distribute": ("visio.flow_patch", "visio.create"),
    "visio.connector_route": ("visio.create", "visio.flow_patch"),
    "visio.connector_waypoints": ("visio.create", "visio.flow_patch"),
    "visio.connector_glue": ("visio.create", "visio.flow_patch"),
    "visio.page_fit": ("visio.create", "visio.flow_patch"),
    "visio.apply_theme": ("visio.create", "visio.flow_patch"),
    "visio.set_page": ("visio.create", "visio.flow_patch"),
    "visio.add_legend": ("visio.create", "visio.flow_patch"),
    "visio.add_title": ("visio.create", "visio.flow_patch"),
    "visio.lane_add": ("visio.flow_patch", "visio.create"),
    "visio.lane_remove": ("visio.flow_patch", "visio.create"),
    "visio.lane_rename": ("visio.flow_patch", "visio.create"),
    "visio.lane_reorder": ("visio.flow_patch", "visio.create"),
    "visio.page_add": ("visio.create", "visio.flow_patch"),
    "visio.page_delete": ("visio.create", "visio.flow_patch"),
    "visio.page_rename": ("visio.page_add", "visio.create", "visio.flow_patch"),
    "visio.page_reorder": ("visio.create", "visio.flow_patch"),
    "visio.page_duplicate": ("visio.page_add", "visio.create", "visio.flow_patch"),
    "visio.export_pdf": ("visio.export", "visio.create"),
    "visio.export_png": ("visio.export", "visio.create"),
    "visio.export_svg": ("visio.export", "visio.read", "visio.create"),
    "visio.export_json": ("visio.export", "visio.read", "visio.create"),
    "visio.export_mermaid": ("visio.export", "visio.read", "visio.create"),
    "visio.render": ("visio.export", "visio.create", "visio.read"),
    "visio.flow_read": ("visio.read", "visio.create"),
    "visio.flow_validate": ("visio.read", "visio.create"),
    "visio.check_overlap": ("visio.read", "visio.create"),
    "visio.inspect": ("visio.read", "visio.flow_read", "visio.create"),
    "visio.shape_data_get": ("visio.read", "visio.flow_read", "visio.create"),
    "visio.shape_data_set": ("visio.flow_patch", "visio.create"),
    "visio.set_alt_text": ("visio.flow_patch", "visio.create"),
    "visio.add_comment": ("visio.flow_patch", "visio.create"),
    "visio.add_link": ("visio.flow_patch", "visio.create"),
    "visio.check_contrast": ("visio.read", "visio.flow_read", "visio.create"),
    "visio.check_reading_order": ("visio.read", "visio.flow_read", "visio.create"),
    "visio.audit": ("visio.read", "visio.flow_read", "visio.create"),
    "visio.add_page_link": ("visio.create", "visio.flow_patch"),
    "visio.layer_list": ("visio.read", "visio.inspect", "visio.create"),
    "visio.layer_add": ("visio.create", "visio.flow_patch"),
    "visio.layer_assign": ("visio.create", "visio.flow_patch"),
    "visio.layer_delete": ("visio.create", "visio.flow_patch"),
    "visio.stencil_list": ("visio.read", "visio.create"),
    "visio.master_list": ("visio.read", "visio.create"),
    "visio.master_use": ("visio.create",),
    "visio.template_list": ("visio.read", "visio.create"),
    "visio.template_use": ("visio.create",),
    "visio.check_flow": ("visio.flow_validate", "visio.read", "visio.create"),
    "visio.check_lanes": ("visio.flow_validate", "visio.read", "visio.create"),
    "visio.check_links": ("visio.flow_validate", "visio.read", "visio.create"),
    "visio.flow_diff": ("visio.flow_read", "visio.read", "visio.create"),
    "visio.flow_extract": ("visio.flow_patch", "visio.create", "visio.read"),
    "visio.flow_extract_subflow": ("visio.flow_patch", "visio.create", "visio.read"),
    "visio.flow_merge": ("visio.flow_patch", "visio.create", "visio.flow_diff"),
}
# 这些动作会拉起独立浏览器（托管 profile + 产物存储），因此和别的浏览器工具一样
# 需要显式策略授权。
#
# 注意：`workspace.preview.start` **不在**这个集合里——它只是把授权目录里的静态文件
# 起成一个本地预览服务器，自己不驱动浏览器，权限由「本地目录授权」这条线管
# （见下面 LOCAL_DIRECTORY_TOOLS 分支）。
PREVIEW_CHECKS = {"workspace.smoke_test", "workspace.compare_layout"}
DIRECTORY_RESTRICTED_BUILTINS = (
    DEFAULT_ALLOWED_TOOLS
    # The gateway binds scheduling operations to the calling agent. Writes
    # still require a policy grant and cannot select another agent's jobs.
    | CRON_TOOL_NAMES
    | TREE_TOOL_NAMES
    # These handlers revalidate the grant at execution. Keep the dedicated
    # browser and offline-executor checks ahead of this set in the gate below.
    | LOCAL_DIRECTORY_TOOLS
    | frozenset(GIT_TOOL_NAMES)
    | frozenset(developer_catalog.BROWSER)
    | {
        "skill.list",
        "workspace.managed_list",
        "workspace.managed_read",
        "workspace.managed_search",
        "workspace.managed_edit",
        "workspace.managed_deliver",
        "workspace.managed_write",
        "workspace.managed_run",
        "echo",
        "current_time",
        "desktop.backend_status",
        "desktop.installed_software",
        "browser.navigate",
        "browser.dom_tree",
        "browser.screenshot",
        "browser.click",
        "browser.fill",
        "browser.type",
        "browser.press",
        "browser.select",
        "browser.scroll",
        "browser.hover",
        "browser.wait",
        "browser.wait_for_stable",
        "browser.go_back",
        "browser.go_forward",
        "browser.reload",
        "browser.compare_screenshots",
        "browser.capture_layout",
        "browser.explain_click",
        "browser.inspect_assets",
        "browser.capture_state",
        "browser.network_summary",
        "browser.console_logs",
        "browser.failed_requests",
        "browser.slow_requests",
        "browser.set_viewport",
    }
)


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    reason: str
    effect: str | None = None
    rule_id: str | None = None
    # 命中的规则可以覆盖工具上的审批链
    approval_flow_id: str | None = None


class PolicyEngine:
    def __init__(self, db: Session) -> None:
        self._db = db

    def evaluate_tool(
        self, *, agent_id: str | None, tool: ToolDefinition, team_dispatch: bool = False
    ) -> PolicyDecision:
        if tool.name in developer_catalog.WINDOWS:
            if (
                not agent_id
                or current_tenant() != DEFAULT_TENANT
                or not window_scope.enabled(agent_id)
                or tool.execution_type != "builtin"
                or not tool.requires_approval
                or tool.read_only != developer_catalog.WINDOWS[tool.name][2]
            ):
                return PolicyDecision(False, "未绑定可用的 Windows 窗口或审批配置无效", DENY)
            return self.evaluate(agent_id=agent_id, tool_name=tool.name, exact_allow=True)
        if tool.name in local_catalog.TOOLS:
            access = self._local_directory_access(agent_id)
            read = tool.name in local_catalog.READ
            if tool.execution_type != "builtin" or tool.read_only != read or access not in {"read", "edit"}:
                return PolicyDecision(False, "本地目录授权无效或已变更", DENY)
            if not read and access != "edit":
                return PolicyDecision(False, "生成文档或媒体产物需要本地目录编辑权限。", DENY)
            decision = self.evaluate(agent_id=agent_id, tool_name=tool.name, exact_allow=True)
            if decision.rule_id is None:
                for alias in LOCAL_TOOL_ALIASES.get(tool.name, ()):
                    decision = self.evaluate(agent_id=agent_id, tool_name=alias, exact_allow=True)
                    if decision.rule_id is not None:
                        return decision
            return decision
        if tool.name in sqlite_tools.TOOLS:
            if (
                tool.execution_type != "builtin"
                or not tool.read_only
                or not self._local_directory_access(agent_id)
            ):
                return PolicyDecision(False, "本地目录授权无效或已变更", DENY)
            return self.evaluate(agent_id=agent_id, tool_name=tool.name, exact_allow=True)
        if tool.name in project_shell.TOOLS:
            if (
                tool.execution_type != "builtin"
                or not agent_id
                or current_tenant() != DEFAULT_TENANT
                or not self._local_directory_access(agent_id)
            ):
                return PolicyDecision(False, "本地目录授权无效或已变更", DENY)
            if tool.name in project_shell.WRITES and tool.read_only:
                return PolicyDecision(False, "写入或执行工具不可标记为只读", DENY)
            if tool.name in project_shell.EXEC:
                config = shell.shell_config(self._db, agent_id)
                if config.get("mode") != "local" or not shell.valid_grant(self._db.get(Agent, agent_id), config):
                    return PolicyDecision(False, project_shell.local_required().message, DENY)
                if not desktop_shell.available("local"):
                    return PolicyDecision(False, desktop_shell.unavailable().message, DENY)
                return self.evaluate(agent_id=agent_id, tool_name=tool.name, exact_allow=True)
            decision = self.evaluate(agent_id=agent_id, tool_name=tool.name)
            if decision.rule_id is not None:
                return decision
            return PolicyDecision(True, "Agent 本地目录权限已授权", ALLOW)
        if tool.name in scoped.TOOLS and tool.execution_type == "builtin":
            if not tool.requires_approval or tool.read_only or not scoped.operations(agent_id, tool.name):
                return PolicyDecision(False, scoped.denied().message, DENY)
            return self.evaluate(agent_id=agent_id, tool_name=tool.name, exact_allow=True)
        if tool.name == "shell.exec" and agent_id:
            config = shell.shell_config(self._db, agent_id)
            if config.get("mode") in desktop_shell.MODES:
                if not shell.valid_grant(self._db.get(Agent, agent_id), config):
                    return PolicyDecision(False, shell.edit_required_error().message, DENY)
                if (
                    tool.execution_type != "executor"
                    or tool.read_only
                    or (tool.config or {}).get("inputs")
                    or not desktop_shell.available(config["mode"])
                ):
                    return PolicyDecision(False, desktop_shell.unavailable().message, DENY)
                return self.evaluate(agent_id=agent_id, tool_name=tool.name, exact_allow=True)
            if config.get("mode") == "workspace":
                if not shell.valid_grant(self._db.get(Agent, agent_id), config):
                    return PolicyDecision(False, shell.edit_required_error().message, DENY)
                if (
                    tool.execution_type != "executor"
                    or tool.read_only
                    or not self.tool_has_directory_isolation(tool)
                ):
                    return PolicyDecision(False, shell.offline_error().message, DENY)
            elif config.get("mode") != "isolated":
                return PolicyDecision(False, shell.disabled_error().message, DENY)
        if (
            team_dispatch
            and tool.execution_type == "builtin"
            and tool.name in {"spawn_subagent", "spawn_subagents"}
        ):
            return self.evaluate(agent_id=agent_id, tool_name=tool.name)
        if (
            tool.name
            in {
                "workspace.managed_write",
                "workspace.managed_run",
                "workspace.managed_edit",
                "workspace.managed_deliver",
            }
            and tool.read_only
        ):
            return PolicyDecision(allowed=False, reason="写入或执行工具不可标记为只读", effect=DENY)
        if tool.name in {"workspace.managed_run", "workspace.run_script"} and not offline_executor_available():
            return PolicyDecision(allowed=False, reason="需要离线 Docker 或 gVisor 执行器", effect=DENY)
        if tool.name in LOCAL_DIRECTORY_TOOLS or tool.name in TREE_TOOL_NAMES:
            agent = self._db.get(Agent, agent_id) if agent_id else None
            is_write = tool.name in LOCAL_DIRECTORY_WRITE_TOOLS or tool.name == "workspace.run_script"
            if (
                settings.local_directory_config_file
                and current_tenant() == DEFAULT_TENANT
                and agent
                and tool.execution_type == "builtin"
                and agent.local_directory_access in {"read", "edit"}
                and agent.local_directory_grant_key
                and agent.local_directory_grant_key == local_directory_grant_key(agent.id)
                and (not is_write or (agent.local_directory_access == "edit" and not tool.read_only))
            ):
                decision = self.evaluate(agent_id=agent_id, tool_name=tool.name)
                if (
                    decision.rule_id is not None
                    or tool.name == "workspace.run_script"
                    or tool.name in PREVIEW_CHECKS
                ):
                    return decision
                return PolicyDecision(allowed=True, reason="Agent 本地目录权限已授权", effect=ALLOW)
            return PolicyDecision(
                allowed=False,
                reason=(
                    "未授权本地目录：该操作需要 Agent 获得本地目录权限。"
                    "请 Agent 所有者在该 Agent 的权限设置中授予本地目录 read/edit 权限后重试。"
                ),
                effect=DENY,
            )
        if tool.name in GIT_TOOL_NAMES and tool.execution_type == "builtin":
            # git 工具的仓库范围由全局 git_repository_roots 划定；对开启了目录隔离的
            # Agent 再收紧一层：只能操作其授权目录内的仓库（执行层用同一个根做包含性校验）。
            access = self._local_directory_access(agent_id)
            if access is not None:
                if not getattr(tool, "read_only", False) and access != "edit":
                    return PolicyDecision(
                        allowed=False,
                        reason=(
                            "未授权本地目录写入：该 Agent 的本地目录权限为只读，不能执行 git 写操作。"
                            "请 Agent 所有者将其本地目录权限提升为 edit 后重试。"
                        ),
                        effect=DENY,
                    )
                # 目录隔离只负责「能不能碰这个目录」；git 是否放行仍按策略规则（默认拒绝）。
                return self.evaluate(agent_id=agent_id, tool_name=tool.name)
            if self.directory_guard_enabled(agent_id):
                return PolicyDecision(
                    allowed=False,
                    reason=(
                        "未授权本地目录：git 工具仅可操作该 Agent 的授权目录内的仓库。"
                        "请为 Agent 授予本地目录权限，并确认目标仓库位于授权目录内。"
                    ),
                    effect=DENY,
                )
        if not self.tool_has_directory_isolation(tool) and self.directory_guard_enabled(agent_id):
            return PolicyDecision(
                allowed=False,
                reason=(
                    "未接入目录隔离：该工具的执行范围无法被目录隔离约束，已拒绝执行。"
                    "请 Agent 所有者改用已接入隔离的工具，或由管理员启用离线执行器"
                    "（executor 沙箱）后重试。"
                ),
                effect=DENY,
            )
        return self.evaluate(agent_id=agent_id, tool_name=tool.name)

    def tool_has_directory_isolation(self, tool: ToolDefinition) -> bool:
        """该工具的执行路径是否已接入目录隔离。

        目录隔离开启后，只有三类执行路径可信：白名单内置工具、接入离线沙箱的
        executor 工具、以及隔离插件。其余工具（例如未启用执行器时的 ``shell.exec``）
        不应提供给模型，也不应被放行。
        """
        if tool.execution_type == "builtin" and tool.name in developer_catalog.WINDOWS:
            return bool(tool.requires_approval)
        if tool.execution_type == "builtin" and tool.name in local_catalog.TOOLS:
            return tool.read_only == (tool.name in local_catalog.READ)
        if tool.execution_type == "builtin" and tool.name in sqlite_tools.TOOLS:
            return bool(tool.read_only)
        if tool.execution_type == "builtin" and tool.name in project_shell.TOOLS:
            return True
        if tool.execution_type == "builtin" and tool.name in scoped.TOOLS:
            return bool(tool.requires_approval and not tool.read_only)
        if tool.execution_type == "builtin" and tool.name == "workspace.run_script":
            return not tool.read_only and offline_executor_available()
        if tool.execution_type == "builtin" and tool.name in PREVIEW_CHECKS:
            return bool(settings.browser_enabled)
        if tool.execution_type == "builtin" and tool.name in DIRECTORY_RESTRICTED_BUILTINS:
            return True
        config = getattr(tool, "config", None) or {}
        if tool.execution_type == "executor" and str(config.get("runtime") or "") == "monty":
            # 语言级沙箱没有文件系统、网络和进程能力，天然满足目录隔离。
            return True
        if tool.execution_type == "executor" and offline_executor_available() and not config.get("inputs"):
            return True
        if tool.execution_type == "plugin":
            plugin = find_plugin(str(config.get("plugin") or "").strip())
            if plugin is not None and (
                (tool.name == plugin.name and supports_text_plugin(plugin))
                or isolated_plugin_entry(plugin) is not None
            ):
                return True
        return False

    def _local_directory_access(self, agent_id: str | None) -> str | None:
        """Agent 当前有效的本地目录权限（read/edit）；授权无效或已变更返回 None。"""
        if not agent_id or not settings.local_directory_config_file or current_tenant() != DEFAULT_TENANT:
            return None
        agent = self._db.get(Agent, agent_id)
        if (
            agent is not None
            and agent.local_directory_access in {"read", "edit"}
            and agent.local_directory_grant_key
            and agent.local_directory_grant_key == local_directory_grant_key(agent.id)
        ):
            return agent.local_directory_access
        return None

    def directory_guard_enabled(self, agent_id: str | None) -> bool:
        if agent_id is None:
            return False
        if agent_id in settings.local_directory_restricted_agents:
            return True
        agent = self._db.get(Agent, agent_id)
        return bool(agent and (agent.directory_guard_enabled or agent.local_directory_access in {"read", "edit"}))

    def evaluate(self, *, agent_id: str | None, tool_name: str, exact_allow: bool = False) -> PolicyDecision:
        """按「优先级 → 适用范围 → deny 优先」的顺序选出生效规则。"""
        statements = (
            select(PolicyRule)
            .where(PolicyRule.enabled.is_(True))
            .where(or_(PolicyRule.agent_id == agent_id, PolicyRule.agent_id.is_(None)))
            .where(or_(PolicyRule.tool_name == tool_name, PolicyRule.tool_name == ANY_TOOL))
        )
        rules = self._db.scalars(statements).all()
        if exact_allow:
            rules = [
                rule
                for rule in rules
                if rule.effect == DENY or (rule.agent_id == agent_id and rule.tool_name == tool_name)
            ]
        if not rules:
            # 平台内建的只读工具（如 artifact.read）在没有任何规则时默认放行：
            # 它是平台能力，不是用户注册的工具，要求每个人手工加规则才能用
            # 只会让人误以为功能坏了。**显式 deny 仍然生效**——只要有规则命中，
            # 就完全按规则裁决（上面已经走到这里说明没有规则命中）。
            if tool_name in DEFAULT_ALLOWED_TOOLS:
                return PolicyDecision(
                    allowed=True,
                    reason="平台内建只读工具，默认放行",
                    effect=ALLOW,
                )
            return PolicyDecision(
                allowed=False,
                reason="没有匹配的策略规则，按默认拒绝处理",
            )

        best = min(rules, key=self._rank)
        return PolicyDecision(
            allowed=best.effect == ALLOW,
            reason=f"命中策略规则 {best.id}（{best.effect}，priority={best.priority}）",
            effect=best.effect,
            rule_id=best.id,
            approval_flow_id=best.approval_flow_id,
        )

    @staticmethod
    def _rank(rule: PolicyRule) -> tuple[int, int, int, str]:
        # priority 大者优先；agent 专属规则优先于全局规则；同层 deny 优先于 allow。
        return (
            -rule.priority,
            0 if rule.agent_id else 1,
            0 if rule.effect == DENY else 1,
            rule.id,
        )
