"""Bounded project discovery and progress signals for the tool loop."""

import hashlib
import json
import re
from uuid import uuid4

from app.services.agents.runtime.chat_control import signature as call_signature
from app.services.model_providers.model_gateway import ModelReply, ToolCall

ALIASES = {
    "登录": "login auth session",
    "注册": "register signup",
    "对话": "chat conversation",
    "任务": "task run",
    "支付": "pay billing",
    "订单": "order",
    "用户": "user",
    "权限": "auth permission",
    "搜索": "search",
    "设置": "settings config",
    "消息": "message",
    "工具": "tool",
    "测试": "test",
}


def project_terms(text):
    terms = re.findall(r"[a-z][a-z0-9_-]{2,}", text.lower())
    for word, keywords in ALIASES.items():
        if word in text:
            terms.extend([word, *keywords.split()])
    return list(dict.fromkeys(terms))[:48]


STACK = {
    "package.json": "Node.js",
    "tsconfig.json": "TypeScript",
    "pyproject.toml": "Python",
    "requirements.txt": "Python",
    "Cargo.toml": "Rust",
    "go.mod": "Go",
    "pom.xml": "Maven",
    "build.gradle": "Gradle",
    "composer.json": "PHP",
    "vite.config.ts": "Vite",
    "next.config.js": "Next.js",
    "Dockerfile": "Docker",
}


def explore(ctx, names):
    d = ctx.data["delivery"]
    if not d.get("project") or d.get("explored") or d["restricted"] or "local_directory.list" not in names:
        return None
    d["explored"] = True
    call = ToolCall(
        id="scan_" + uuid4().hex[:20], name="local_directory.list", arguments={"path": ".", "depth": 2}
    )
    return ModelReply(tool_calls=(call,))


def track_project(d, call, result, bad, recorder, turn):
    if not d.get("project"):
        return
    if not bad and call.name == "local_directory.list":
        paths = [
            r["path"] for r in result.get("entries", []) if isinstance(r, dict) and isinstance(r.get("path"), str)
        ]
        paths = [p for p in paths if not set(p.split("/")) & {".git", "node_modules", ".venv", "dist", "target"}]
        stack = sorted({STACK[p.split("/")[-1]] for p in paths if p.split("/")[-1] in STACK})
        hits = [p for p in paths if any(t in p.lower() for t in d["terms"])][:10]
        d["stack"] = sorted(set(d.get("stack", []) + stack))
        d["impact"] = list(dict.fromkeys(d.get("impact", []) + hits))[:12]
        recorder.event("project.scope", iteration=turn, stack=d["stack"], paths=d["impact"], count=len(paths))
    args = getattr(call, "arguments", {}) or {}
    if not bad and call.name in {
        "local_directory.create",
        "local_directory.modify",
        "local_directory.edit",
        "workspace.managed_write",
        "workspace.managed_edit",
    }:
        path = str(args.get("path", ""))
        if re.search(r"(^|/)(__tests__|tests?)/|(^|/)test_|(_test|\.test|\.spec)\.", path):
            d["test_written"] = True
            recorder.event("project.test_written", iteration=turn, path=path)
        d["recent"] = []
        d["stalled"] = False
        return
    signature = hashlib.sha256(
        json.dumps([call.name, args, bad, result], sort_keys=True, default=str).encode()
    ).hexdigest()
    history = d.setdefault("recent", [])
    history.append(signature)
    del history[:-8]
    d["stalled"] = history.count(signature) >= 3
    if d["stalled"]:
        d["last_stall"] = call_signature(call)
        recorder.event("task.stalled", tool=call.name, iteration=turn)


def suggestions(d):
    if not d.get("project"):
        return []
    tips = ["根据目录和需求分析受影响的实现、调用方及测试。先核实依赖再修改，失败时更新计划，禁止绕过审批。"]
    if d.get("stack"):
        tips.append("已发现技术栈：" + ", ".join(d["stack"]))
    if d.get("stalled"):
        tips.append("多次操作没有新证据。停止重复，改用不同验证路径或报告阻塞。")
    if d.get("writes") and not d.get("test_written") and not d["restricted"]:
        tips.append(
            "对本次代码行为变更，按项目现有测试框架生成并写入覆盖正常和边界情况的单元测试。仅限授权范围，不修改已有断言来消除失败。"
        )
    return tips
