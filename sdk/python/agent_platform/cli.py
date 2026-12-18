"""命令行入口：`agent-platform <资源> <动作>`。

设计取舍：

- **只做薄封装**：CLI 不实现业务逻辑，也不缓存状态，每条命令一次请求；
- **默认输出 JSON**：脚本里 `jq` 能直接吃；列表类命令才走表格；
- **凭据只从环境变量或参数来**：不落配置文件，避免把 key 写进仓库。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable
from typing import Any

from .client import DEFAULT_URL, ApiError, Client


def _client(args: argparse.Namespace) -> Client:
    base = args.url or os.environ.get("AGENT_PLATFORM_URL") or DEFAULT_URL
    key = args.api_key or os.environ.get("AGENT_PLATFORM_API_KEY") or ""
    return Client(base, key)


def _emit(payload: Any, out: Callable[[str], None]) -> None:
    out(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def _table(rows: list[dict[str, Any]], columns: tuple[str, ...], out: Callable[[str], None]) -> None:
    widths = {name: len(name) for name in columns}
    for row in rows:
        for name in columns:
            widths[name] = max(widths[name], len(str(row.get(name, ""))))
    out("  ".join(name.ljust(widths[name]) for name in columns))
    for row in rows:
        out("  ".join(str(row.get(name, "")).ljust(widths[name]) for name in columns))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agent-platform", description="Agent Platform CLI")
    parser.add_argument("--url", help=f"API 根地址（默认 {DEFAULT_URL}）")
    parser.add_argument("--api-key", help="API Key（默认读 AGENT_PLATFORM_API_KEY）")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("health", help="健康检查")

    connectors = sub.add_parser("connectors", help="连接器（第三方 MCP 接入）").add_subparsers(
        dest="action", required=True
    )
    connectors.add_parser("catalog", help="列出连接器目录")
    connectors.add_parser("list", help="列出已建立的连接")
    connect = connectors.add_parser("create", help="建立一条连接")
    connect.add_argument("kind")
    connect.add_argument("--name", default="")
    connect.add_argument("--scope", default="personal", choices=["personal", "tenant"])
    connect.add_argument("--token", help="非 OAuth 连接器的凭证（OAuth 请走 authorize）")
    connect.add_argument("--allowed-tools", nargs="*", default=[])
    connect.add_argument("--allowed-agents", nargs="*", default=[])
    remove = connectors.add_parser("delete", help="断开连接")
    remove.add_argument("instance_id")
    probe = connectors.add_parser("test", help="探活")
    probe.add_argument("instance_id")
    sync = connectors.add_parser("sync", help="同步工具到注册表")
    sync.add_argument("instance_id")
    authorize = connectors.add_parser("authorize", help="获取 OAuth 授权地址")
    authorize.add_argument("kind")
    authorize.add_argument("instance_id")

    agents = sub.add_parser("agents", help="Agent 管理").add_subparsers(dest="action", required=True)
    agents.add_parser("list", help="列出 Agent")
    get = agents.add_parser("get", help="查看一个 Agent")
    get.add_argument("agent_id")
    create = agents.add_parser("create", help="创建 Agent")
    create.add_argument("--name", required=True)
    create.add_argument("--model")
    create.add_argument("--prompt")
    create.add_argument("--description")

    models = sub.add_parser("models", help="模型目录与提供商").add_subparsers(
        dest="action", required=True
    )
    models.add_parser("list", help="列出生效模型")
    models.add_parser("discover", help="从兼容接口发现模型")
    models.add_parser("providers", help="列出已配置提供商")
    models.add_parser("presets", help="列出提供商预设")
    models.add_parser("default", help="查看默认模型")
    model_default_set = models.add_parser("default-set", help="设置默认模型；空字符串表示清除")
    model_default_set.add_argument("model")
    model_provider_set = models.add_parser("provider-set", help="创建或更新模型提供商")
    model_provider_set.add_argument("provider_id")
    model_provider_set.add_argument("--name", required=True)
    model_provider_set.add_argument("--base-url", required=True)
    model_provider_set.add_argument("--api-key")
    model_provider_set.add_argument("--enabled", action=argparse.BooleanOptionalAction, default=False)
    model_provider_set.add_argument("--models", nargs="*", default=[])
    model_test = models.add_parser("test", help="测试提供商并列出可用模型")
    model_test.add_argument("provider_id")

    skills = sub.add_parser("skills", help="技能管理").add_subparsers(dest="action", required=True)
    skills.add_parser("list", help="列出技能")
    skill_get = skills.add_parser("get", help="查看技能")
    skill_get.add_argument("skill_id")
    skill_create = skills.add_parser("create", help="创建技能")
    skill_create.add_argument("--name", required=True)
    skill_create.add_argument("--description", default="")
    skill_content = skill_create.add_mutually_exclusive_group(required=True)
    skill_content.add_argument("--instructions")
    skill_content.add_argument("--file", help="指令文件；- 表示 stdin")
    skill_create.add_argument("--disabled", action="store_true")
    skill_import = skills.add_parser("import", help="导入 SKILL.md")
    skill_import.add_argument("file", help="SKILL.md；- 表示 stdin")
    skill_update = skills.add_parser("update", help="更新技能")
    skill_update.add_argument("skill_id")
    skill_update.add_argument("--description")
    skill_update.add_argument("--instructions")
    skill_update.add_argument("--file", help="指令文件；- 表示 stdin")
    for action in ("enable", "disable", "delete"):
        command = skills.add_parser(action, help=f"{action} 技能")
        command.add_argument("skill_id")

    chat = sub.add_parser("chat", help="发消息").add_subparsers(dest="action", required=True)
    send = chat.add_parser("send", help="给 Agent 发一条消息")
    send.add_argument("--agent", required=True, help="Agent id")
    send.add_argument("--message", required=True)
    send.add_argument("--conversation", help="复用已有会话；不给则新建")
    send.add_argument("--mode", choices=("ask", "plan", "craft"))

    runs = sub.add_parser("runs", help="运行记录").add_subparsers(dest="action", required=True)
    runs_list = runs.add_parser("list", help="列出运行")
    runs_list.add_argument("--agent")
    runs_list.add_argument("--limit", type=int, default=20)

    usage = sub.add_parser("usage", help="用量").add_subparsers(dest="action", required=True)
    overview = usage.add_parser("overview", help="窗口内总量")
    overview.add_argument("--days", type=int, default=30)

    secrets = sub.add_parser("secrets", help="凭据").add_subparsers(dest="action", required=True)
    secrets.add_parser("list", help="列出凭据（只有元数据）")
    put = secrets.add_parser("put", help="创建或轮换")
    put.add_argument("name")
    put.add_argument("--value", help="不给则从 stdin 读，避免进 shell 历史")
    rm = secrets.add_parser("rm", help="删除")
    rm.add_argument("secret_id")

    workflow = sub.add_parser("workflow", help="工作流编排").add_subparsers(dest="action", required=True)
    workflow.add_parser("list", help="列出工作流定义")
    wf_get = workflow.add_parser("get", help="查看一个定义")
    wf_get.add_argument("workflow_id")
    wf_create = workflow.add_parser("create", help="从文件创建定义")
    wf_create.add_argument("--name", required=True)
    wf_create.add_argument("--file", required=True, help="DSL 文件（JSON 或 YAML）；- 表示 stdin")
    wf_create.add_argument("--description")
    wf_validate = workflow.add_parser("validate", help="只校验，不落库")
    wf_validate.add_argument("--file", required=True, help="DSL 文件；- 表示 stdin")
    wf_diagram = workflow.add_parser("diagram", help="输出 mermaid 流程图")
    wf_diagram.add_argument("workflow_id")
    wf_run = workflow.add_parser("run", help="运行一次")
    wf_run.add_argument("workflow_id")
    wf_run.add_argument("--input", help='输入 JSON 对象，例如 \'{"topic":"周报"}\'')
    wf_run.add_argument("--file", help="输入 JSON 文件；- 表示 stdin")
    wf_run.add_argument("--wait", action="store_true", help="等到结束或等审批")
    wf_run.add_argument("--timeout", type=int, default=120, help="--wait 的超时秒数")
    wf_executions = workflow.add_parser("executions", help="执行列表")
    wf_executions.add_argument("--workflow")
    wf_executions.add_argument("--status")
    wf_executions.add_argument("--limit", type=int, default=20)
    wf_status = workflow.add_parser("status", help="执行详情（含每个节点产出）")
    wf_status.add_argument("execution_id")
    wf_approve = workflow.add_parser("approve", help="批准或拒绝挂起的审批节点")
    wf_approve.add_argument("execution_id")
    wf_approve.add_argument("--reject", action="store_true", help="拒绝而不是批准")
    wf_approve.add_argument("--reason")
    wf_approve.add_argument("--token")
    wf_resume = workflow.add_parser("resume", help="续跑一个未结束的执行")
    wf_resume.add_argument("execution_id")

    bridge = sub.add_parser("bridge", help="实例互联（跨实例使用对端 Agent）").add_subparsers(
        dest="action", required=True
    )
    bridge.add_parser("list", help="列出已建立的连接")
    bridge_connect = bridge.add_parser("connect", help="建立一条出站连接")
    bridge_connect.add_argument("--base-url", required=True, help="对端地址（https://peer）")
    bridge_connect.add_argument("--api-key", required=True, help="对端管理员签发的 API Key")
    bridge_connect.add_argument("--name", default="", help="连接名（默认用地址）")
    bridge_disconnect = bridge.add_parser("disconnect", help="断开并删除连接")
    bridge_disconnect.add_argument("connection", help="connection_id 或连接主键")
    bridge_test = bridge.add_parser("test", help="测试连接并返回对端 Agent 数")
    bridge_test.add_argument("connection")
    bridge.add_parser("agents", help="列出所有连接上的远程 Agent")
    bridge_approvals = bridge.add_parser("approvals", help="列出对端待审批")
    bridge_approvals.add_argument("--status", default="pending")
    bridge_approve = bridge.add_parser("approve", help="代为批准对端审批")
    bridge_approve.add_argument("connection")
    bridge_approve.add_argument("approval_id")
    bridge_approve.add_argument("--reason")
    bridge_reject = bridge.add_parser("reject", help="代为拒绝对端审批")
    bridge_reject.add_argument("connection")
    bridge_reject.add_argument("approval_id")
    bridge_reject.add_argument("--reason")

    return parser


def _read_text(path: str) -> str:
    """`-` 表示 stdin：方便 `cat spec.yaml | agent-platform workflow create ... -`。"""
    if path == "-":
        return sys.stdin.read()
    with open(path, encoding="utf-8") as handle:  # noqa: PTH123 - 用户给的路径
        return handle.read()


def _wait(api: Client, execution_id: str, timeout: int) -> dict[str, Any]:
    """轮询到终态或等审批。睡眠放在这里而不是每条命令：只有 --wait 才需要等。"""
    deadline = time.time() + max(0, timeout)
    while True:
        item = api.get_workflow_execution(execution_id)
        if item.get("status") in ("succeeded", "failed", "waiting_approval"):
            return item
        if time.time() >= deadline:
            return item
        time.sleep(1)


def run(
    argv: list[str],
    *,
    client: Client | None = None,
    out: Callable[[str], None] = print,
) -> int:
    """执行一条命令。测试里传假 client 与 out，就能不碰网络地断言行为。"""
    args = build_parser().parse_args(argv)
    api = client or _client(args)
    try:
        if args.command == "health":
            out(json.dumps(api.health(), ensure_ascii=False, sort_keys=True))
            return 0
        if args.command == "agents":
            if args.action == "list":
                page = api.list_agents()
                _table(page.get("items", []), ("id", "name", "model"), out)
                return 0
            if args.action == "get":
                _emit(api.get_agent(args.agent_id), out)
                return 0
            created = api.create_agent(
                args.name,
                model=args.model,
                system_prompt=args.prompt,
                description=args.description,
            )
            _emit(created, out)
            return 0
        if args.command == "chat":
            conversation = (
                args.conversation or api.create_conversation(args.agent, mode=args.mode or "craft")["id"]
            )
            result = api.send_message(conversation, args.message)
            _emit(result, out)
            return 0
        if args.command == "models":
            return _run_models_command(args, api, out)
        if args.command == "skills":
            return _run_skills_command(args, api, out)
        if args.command == "runs":
            page = api.list_runs(agent_id=args.agent, limit=args.limit)
            _table(page.get("items", []), ("id", "status", "model", "started_at"), out)
            return 0
        if args.command == "usage":
            _emit(api.usage_overview(days=args.days), out)
            return 0
        if args.command == "secrets":
            if args.action == "list":
                _table(
                    api.list_secrets(),
                    ("id", "name", "key_version", "updated_at"),
                    out,
                )
                return 0
            if args.action == "put":
                value = args.value or sys.stdin.read().strip()
                if not value:
                    print("secret 值不能为空（用 --value 或 stdin 传入）", file=sys.stderr)
                    return 2
                _emit(api.put_secret(args.name, value), out)
                return 0
            api.delete_secret(args.secret_id)
            out("deleted")
            return 0
        if args.command == "connectors":
            return _run_connectors_command(args, api, out)
        if args.command == "workflow":
            return _run_workflow_command(args, api, out)
        if args.command == "bridge":
            return _run_bridge_command(args, api, out)
    except ApiError as err:
        print(str(err), file=sys.stderr)
        return 1
    return 2


def _run_models_command(args: argparse.Namespace, api: Client, out: Callable[[str], None]) -> int:
    if args.action == "list":
        _table([{"model": model} for model in api.enabled_models()], ("model",), out)
        return 0
    if args.action == "discover":
        _table([{"model": model} for model in api.discover_models()], ("model",), out)
        return 0
    if args.action == "providers":
        _table(api.list_model_providers(), ("id", "name", "enabled", "has_key", "base_url"), out)
        return 0
    if args.action == "presets":
        _table(api.list_model_presets(), ("id", "name", "kind", "base_url"), out)
        return 0
    if args.action == "default":
        _emit(api.default_model(), out)
        return 0
    if args.action == "default-set":
        _emit(api.set_default_model(args.model), out)
        return 0
    if args.action == "provider-set":
        _emit(
            api.save_model_provider(
                args.provider_id,
                name=args.name,
                base_url=args.base_url,
                api_key=args.api_key,
                enabled=args.enabled,
                models=args.models,
            ),
            out,
        )
        return 0
    _table([{"model": model} for model in api.test_model_provider(args.provider_id)], ("model",), out)
    return 0


def _run_skills_command(args: argparse.Namespace, api: Client, out: Callable[[str], None]) -> int:
    if args.action == "list":
        page = api.list_skills(limit=200)
        _table(page.get("items", []), ("id", "name", "enabled", "package_source"), out)
        return 0
    if args.action == "get":
        _emit(api.get_skill(args.skill_id), out)
        return 0
    if args.action == "create":
        instructions = args.instructions if args.instructions is not None else _read_text(args.file)
        _emit(
            api.create_skill(
                args.name,
                instructions,
                description=args.description,
                enabled=not args.disabled,
            ),
            out,
        )
        return 0
    if args.action == "import":
        _emit(api.import_skill(_read_text(args.file)), out)
        return 0
    if args.action == "update":
        if args.instructions is not None and args.file is not None:
            print("--instructions 与 --file 不能同时使用", file=sys.stderr)
            return 2
        patch = {
            key: value
            for key, value in {
                "description": args.description,
                "instructions": _read_text(args.file) if args.file is not None else args.instructions,
            }.items()
            if value is not None
        }
        if not patch:
            print("至少提供一个更新字段", file=sys.stderr)
            return 2
        _emit(api.update_skill(args.skill_id, patch), out)
        return 0
    if args.action in ("enable", "disable"):
        _emit(api.update_skill(args.skill_id, {"enabled": args.action == "enable"}), out)
        return 0
    api.delete_skill(args.skill_id)
    out("deleted")
    return 0


def _run_bridge_command(args: argparse.Namespace, api: Client, out: Callable[[str], None]) -> int:
    """实例互联：建连、测试、列远程 Agent、代批对端审批。"""
    if args.action == "list":
        _table(
            api.list_bridge_connections(),
            ("connection_id", "name", "peer_base_url", "status", "connected"),
            out,
        )
        return 0
    if args.action == "connect":
        _emit(
            api.create_bridge_connection(
                base_url=args.base_url,
                api_key=args.api_key,
                name=args.name or "",
            ),
            out,
        )
        return 0
    if args.action == "disconnect":
        api.delete_bridge_connection(args.connection)
        out("disconnected")
        return 0
    if args.action == "test":
        _emit(api.test_bridge_connection(args.connection), out)
        return 0
    if args.action == "agents":
        rows: list[dict[str, Any]] = []
        for group in api.bridge_agents():
            for agent in group.get("agents", []):
                rows.append(
                    {
                        "connection": group.get("connection_id", ""),
                        "id": agent.get("id", ""),
                        "name": agent.get("name", ""),
                        "model": agent.get("model", ""),
                        "connected": group.get("connected"),
                    }
                )
        _table(rows, ("connection", "id", "name", "model", "connected"), out)
        return 0
    if args.action == "approvals":
        rows = []
        for group in api.bridge_approvals(status=args.status):
            for approval in group.get("approvals", []):
                rows.append(
                    {
                        "connection": group.get("connection_id", ""),
                        "approval_id": approval.get("id", ""),
                        "tool": approval.get("tool_name", ""),
                        "agent": approval.get("agent_id", ""),
                        "status": approval.get("status", ""),
                    }
                )
        _table(rows, ("connection", "approval_id", "tool", "agent", "status"), out)
        return 0
    _emit(
        api.bridge_decide(
            args.connection,
            args.approval_id,
            args.action,
            reason=args.reason,
        ),
        out,
    )
    return 0


def _run_connectors_command(args: argparse.Namespace, api: Client, out: Callable[[str], None]) -> int:
    """连接器子命令：薄封装，凭证只从参数来（OAuth 走浏览器）。"""
    if args.action == "catalog":
        _table(api.list_connectors(), ("kind", "name", "auth_kind", "category"), out)
        return 0
    if args.action == "list":
        _table(api.list_connector_instances(), ("id", "kind", "name", "scope", "status"), out)
        return 0
    if args.action == "create":
        instance = api.create_connector_instance(
            args.kind,
            name=args.name,
            scope=args.scope,
            credentials={"token": args.token} if args.token else {},
            allowed_tools=args.allowed_tools,
            allowed_agent_ids=args.allowed_agents,
        )
        _emit(instance, out)
        if instance.get("status") == "needs_auth":
            out("该连接器走 OAuth：用 `agent-platform connectors authorize <kind> <id>` 取授权地址")
        return 0
    if args.action == "delete":
        api.delete_connector_instance(args.instance_id)
        out("deleted")
        return 0
    if args.action == "test":
        _emit(api.test_connector_instance(args.instance_id), out)
        return 0
    if args.action == "sync":
        result = api.sync_connector_tools(args.instance_id)
        out(f"registered={len(result.get('registered', []))} skipped={len(result.get('skipped', []))}")
        return 0
    payload = api.connector_oauth_url(args.kind, args.instance_id)
    out(payload.get("url", ""))
    return 0


def _run_workflow_command(args: argparse.Namespace, api: Client, out: Callable[[str], None]) -> int:
    """工作流子命令。拆出来只为一件事：`run()` 已经够长，加十个分支就没人看得懂。"""
    if args.action == "list":
        page = api.list_workflows()
        _table(page.get("items", []), ("id", "name", "version", "updated_at"), out)
        return 0
    if args.action == "get":
        _emit(api.get_workflow(args.workflow_id), out)
        return 0
    if args.action == "create":
        # 原样发文件内容：JSON / YAML 都由服务端解析，校验只有一份实现
        _emit(
            api.create_workflow(args.name, _read_text(args.file), description=args.description),
            out,
        )
        return 0
    if args.action == "validate":
        result = api.validate_workflow(_read_text(args.file))
        _emit(result, out)
        out(f"nodes={result.get('node_count')} edges={result.get('edge_count')}")
        return 0
    if args.action == "diagram":
        out(api.workflow_diagram(args.workflow_id)["mermaid"])
        return 0
    if args.action == "run":
        try:
            payload = json.loads(_read_text(args.file) if args.file else (args.input or "{}"))
        except json.JSONDecodeError as err:
            print(f"输入不是合法 JSON：{err}", file=sys.stderr)
            return 2
        started = api.run_workflow(args.workflow_id, payload)
        item = _wait(api, started["id"], args.timeout) if args.wait else started
        _emit(item, out)
        return 0 if item.get("status") != "failed" else 1
    if args.action == "executions":
        page = api.list_workflow_executions(workflow_id=args.workflow, status=args.status, limit=args.limit)
        _table(page.get("items", []), ("id", "status", "step", "created_at"), out)
        return 0
    if args.action == "status":
        _emit(api.get_workflow_execution(args.execution_id), out)
        return 0
    if args.action == "approve":
        _emit(
            api.approve_workflow_execution(
                args.execution_id,
                approved=not args.reject,
                reason=args.reason,
                token=args.token,
            ),
            out,
        )
        return 0
    _emit(api.resume_workflow_execution(args.execution_id), out)
    return 0


def main(argv: list[str] | None = None) -> int:
    return run(list(sys.argv[1:] if argv is None else argv))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
