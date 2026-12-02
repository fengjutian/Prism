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
from typing import Any, Callable

from .client import DEFAULT_URL, ApiError, Client


def _client(args: argparse.Namespace) -> Client:
    base = args.url or os.environ.get("AGENT_PLATFORM_URL") or DEFAULT_URL
    key = args.api_key or os.environ.get("AGENT_PLATFORM_API_KEY") or ""
    return Client(base, key)


def _emit(payload: Any, out: Callable[[str], None]) -> None:
    out(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def _table(
    rows: list[dict[str, Any]], columns: tuple[str, ...], out: Callable[[str], None]
) -> None:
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

    agents = sub.add_parser("agents", help="Agent 管理").add_subparsers(dest="action", required=True)
    agents.add_parser("list", help="列出 Agent")
    get = agents.add_parser("get", help="查看一个 Agent")
    get.add_argument("agent_id")
    create = agents.add_parser("create", help="创建 Agent")
    create.add_argument("--name", required=True)
    create.add_argument("--model")
    create.add_argument("--prompt")
    create.add_argument("--description")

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

    return parser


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
            conversation = args.conversation or api.create_conversation(
                args.agent, mode=args.mode or "craft"
            )["id"]
            result = api.send_message(conversation, args.message)
            _emit(result, out)
            return 0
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
    except ApiError as err:
        print(str(err), file=sys.stderr)
        return 1
    return 2


def main(argv: list[str] | None = None) -> int:
    return run(list(sys.argv[1:] if argv is None else argv))


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
