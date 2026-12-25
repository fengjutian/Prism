"""工作流 DSL：解析、校验、拓扑关系、变量与条件求值、图渲染。

## 为什么是一份声明而不是一堆 if

工作流的价值在于「同一件事跑第二遍还是同一个形状」。所以定义必须是**数据**：
存得进数据库、比得了 diff、校验得了引用。这里的 `WorkflowSpec` 就是这份数据。

## 节点类型 + 一个图语义

节点只描述「做什么」：`agent` / `tool` / `branch` / `loop` / `approval` / `noop`。
**并行不设专门节点**——一个节点出两条边就是并行，一个节点进两条边就是汇聚
（所有前驱都完成才就绪）。少一种节点，少一类 bug。

## 变量：`{{path}}`

`{{input.query}}`、`{{nodes.fetch.text}}`（也可以简写 `{{fetch.text}}`）、
`{{item}}`（循环体里当前元素）、`{{index}}`。整串是变量时返回**原始类型**，
混在文本里时做字符串替换——否则 `{{count}} > 0` 这种比较会把数字变成字符串。

## 边界

条件表达式支持比较、布尔、四则、字符串/集合/字段访问与**白名单纯函数**，
但仍然没有循环、递归、赋值与函数定义——它必定停机，AST 白名单保证不碰
文件/网络/导入。真正的图灵完备属于 `script` 节点：代码在隔离执行器里跑，
有超时与资源上限。
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from importlib import import_module
from typing import Any

_load_yaml = partial(import_module, "yaml")

NODE_KINDS = (
    "agent",
    "tool",
    "branch",
    "loop",
    "approval",
    "noop",
    "script",
    "http",
    "form",
    "delay",
    "subflow",
)
# 这些节点跑完只有一条默认出边
DEFAULT_PORT = "out"
MAX_NODES = 50
MAX_LOOP_ITERATIONS = 50
MAX_SCRIPT_CODE_CHARS = 20_000
MAX_SCRIPT_TIMEOUT_SECONDS = 60.0
MAX_FORM_FIELDS = 20
MAX_HTTP_URL_CHARS = 2048
HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD")
FORM_FIELD_TYPES = ("text", "textarea", "number", "boolean", "select")

_VAR_FULL = re.compile(r"^\{\{\s*(.+?)\s*\}\}$")
_VAR_ANY = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
# 纯路径（不含函数调用）；`items[0]`、`obj["k"]` 都算
_PATH_FULL = re.compile(r"^[A-Za-z_]\w*(?:\.[A-Za-z_]\w*|\.\d+|\[\s*(?:-?\d+|'[^']*'|\"[^\"]*\")\s*\])*$")
_PATH_PART = re.compile(r"^([A-Za-z_]\w*)((?:\[[^\]]*\])*)$")
_BRACKET = re.compile(r"\[([^\]]*)\]")


class WorkflowSpecError(Exception):
    """定义不合法。宿主通常把它映射为 HTTP 422（code=validation_error）。"""

    code = "validation_error"
    status_code = 422

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details


@dataclass(frozen=True)
class Node:
    id: str
    kind: str
    spec: dict[str, Any] = field(default_factory=dict)

    def get(self, key: str, default: Any = None) -> Any:
        return self.spec.get(key, default)

    def label(self) -> str:
        target = self.spec.get("agent") or self.spec.get("tool") or self.spec.get("ask")
        return f"{self.kind}: {target}" if target else self.kind


@dataclass(frozen=True)
class Edge:
    source: str
    target: str
    port: str | None = None

    def matches(self, port: str) -> bool:
        """默认边等价于 `port: out`；条件边必须端口相同才算激活。"""
        return (self.port or DEFAULT_PORT) == port

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"from": self.source, "to": self.target}
        if self.port is not None:
            payload["port"] = self.port
        return payload


@dataclass(frozen=True)
class WorkflowSpec:
    name: str
    nodes: tuple[Node, ...]
    edges: tuple[Edge, ...]
    output: dict[str, Any] | None = None
    failure_policy: str = "fail_fast"

    @property
    def by_id(self) -> dict[str, Node]:
        return {node.id: node for node in self.nodes}

    def predecessors(self, node_id: str) -> list[Edge]:
        return [edge for edge in self.edges if edge.target == node_id]

    def outgoing(self, node_id: str) -> list[Edge]:
        return [edge for edge in self.edges if edge.source == node_id]

    def to_dict(self) -> dict[str, Any]:
        """归一化输出：控制流只留边表。

        `next` / `then` / `else` 已经在 `_build_edges` 里展开成边，如果这里再原样
        写回，重新 `load()` 就会得到两倍边（糖一条、显式一条），分支会被激活两次。
        """
        payload: dict[str, Any] = {
            "name": self.name,
            "nodes": [
                {
                    "id": node.id,
                    "kind": node.kind,
                    **{key: value for key, value in node.spec.items() if key not in ("next", "then", "else")},
                }
                for node in self.nodes
            ],
            "edges": [edge.as_dict() for edge in self.edges],
        }
        if self.output is not None:
            payload["output"] = self.output
        if self.failure_policy != "fail_fast":
            payload["failure_policy"] = self.failure_policy
        return payload


# ---------------------------------------------------------------------------
# 解析与校验
# ---------------------------------------------------------------------------


def load(spec: dict[str, Any] | str) -> WorkflowSpec:
    """把 DSL 变成校验过的 `WorkflowSpec`。任何问题都在这里报出来。"""
    if isinstance(spec, str):
        spec = parse_text(spec)
    if not isinstance(spec, dict):
        raise WorkflowSpecError("工作流定义必须是对象（含 nodes / edges）")

    raw_nodes = spec.get("nodes")
    if not isinstance(raw_nodes, list) or not raw_nodes:
        raise WorkflowSpecError("工作流至少需要一个节点")
    if len(raw_nodes) > MAX_NODES:
        raise WorkflowSpecError(f"节点数不能超过 {MAX_NODES}")

    nodes: list[Node] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_nodes):
        if not isinstance(raw, dict):
            raise WorkflowSpecError(f"第 {index + 1} 个节点不是对象")
        node_id = raw.get("id")
        if not isinstance(node_id, str) or not node_id.strip():
            raise WorkflowSpecError(f"第 {index + 1} 个节点缺少 id")
        node_id = node_id.strip()
        if node_id in seen:
            raise WorkflowSpecError(f"节点 id 重复：{node_id}")
        seen.add(node_id)
        kind = raw.get("kind")
        if kind not in NODE_KINDS:
            raise WorkflowSpecError(f"节点 {node_id} 的 kind 未知：{kind}（支持 {' / '.join(NODE_KINDS)}）")
        rest = {key: value for key, value in raw.items() if key not in ("id", "kind")}
        node = Node(id=node_id, kind=kind, spec=rest)
        _validate_node(node)
        nodes.append(node)

    edges = _build_edges(nodes, spec.get("edges"))
    _validate_edges(nodes, edges)
    _reject_cycles(nodes, edges)

    output = spec.get("output")
    if output is not None and not isinstance(output, dict):
        raise WorkflowSpecError("output 必须是对象（变量到输出的映射）")

    failure_policy = str(spec.get("failure_policy") or "fail_fast")
    if failure_policy not in {"fail_fast", "continue", "allow_partial"}:
        raise WorkflowSpecError("failure_policy must be fail_fast / continue / allow_partial")

    return WorkflowSpec(
        name=str(spec.get("name") or "未命名工作流"),
        nodes=tuple(nodes),
        edges=tuple(edges),
        output=output,
        failure_policy=failure_policy,
    )


def parse_text(text: str) -> dict[str, Any]:
    """接受 JSON 或 YAML。同一份 DSL 两种写法：前端存 JSON，人手写 YAML。"""
    stripped = text.strip()
    if not stripped:
        raise WorkflowSpecError("工作流定义为空")
    if stripped[0] in "{[":
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise WorkflowSpecError(f"JSON 解析失败：{exc}") from exc
    else:
        try:
            yaml = _load_yaml()
        except ImportError as exc:  # pragma: no cover - YAML 支持是可选依赖
            raise WorkflowSpecError("YAML 写法需要安装 PyYAML") from exc
        try:
            parsed = yaml.safe_load(stripped)
        except yaml.YAMLError as exc:
            raise WorkflowSpecError(f"YAML 解析失败：{exc}") from exc
    if not isinstance(parsed, dict):
        raise WorkflowSpecError("工作流定义必须是对象（含 nodes / edges）")
    return parsed


def _validate_node(node: Node) -> None:
    if node.get("join", "all") not in {"all", "any"}:
        raise WorkflowSpecError(f"node {node.id} join must be all / any")
    if node.get("on_error", "fail_fast") not in {"fail_fast", "continue", "allow_partial"}:
        raise WorkflowSpecError(f"node {node.id} on_error must be fail_fast / continue / allow_partial")
    if node.kind == "agent":
        if not node.get("agent"):
            raise WorkflowSpecError(f"节点 {node.id} 缺少 agent（agent id 或名称）")
        if not isinstance(node.get("prompt"), str) or not node.get("prompt", "").strip():
            raise WorkflowSpecError(f"节点 {node.id} 缺少 prompt")
        session = node.get("session", "own")
        if session not in ("own", "shared"):
            raise WorkflowSpecError(
                f"节点 {node.id} 的 session 只能是 own（默认，独立会话）或 shared（同一次执行内共用会话）"
            )
    elif node.kind == "tool":
        if not node.get("tool"):
            raise WorkflowSpecError(f"节点 {node.id} 缺少 tool（工具名）")
        if node.get("input") is not None and not isinstance(node.get("input"), dict):
            raise WorkflowSpecError(f"节点 {node.id} 的 input 必须是对象")
    elif node.kind == "branch":
        if not isinstance(node.get("when"), str) or not node.get("when", "").strip():
            raise WorkflowSpecError(f"节点 {node.id} 缺少 when 条件")
        # 出边是 then / else 还是显式 edges，两种写法都行；
        # 「至少一条出边」在 `_validate_edges` 里统一校验（那里已经展开过糖）。
    elif node.kind == "approval":
        if not isinstance(node.get("ask"), str) or not node.get("ask", "").strip():
            raise WorkflowSpecError(f"节点 {node.id} 缺少 ask（审批提示）")
    elif node.kind == "loop":
        if node.get("over") is None and node.get("times") is None:
            raise WorkflowSpecError(f"循环节点 {node.id} 需要 over 或 times")
        step = node.get("step")
        if not isinstance(step, dict):
            raise WorkflowSpecError(f"循环节点 {node.id} 缺少内联 step（每轮做什么）")
        step_kind = step.get("kind")
        if step_kind not in ("agent", "tool", "noop"):
            raise WorkflowSpecError(f"循环节点 {node.id} 的 step.kind 只支持 agent / tool / noop，不支持嵌套循环")
        _validate_node(Node(id=f"{node.id}.step", kind=step_kind, spec=step))
        limit = node.get("max")
        if limit is not None:
            if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
                raise WorkflowSpecError(f"循环节点 {node.id} 的 max 必须是正整数")
            if limit > MAX_LOOP_ITERATIONS:
                raise WorkflowSpecError(f"循环节点 {node.id} 的 max 不能超过 {MAX_LOOP_ITERATIONS}")
    elif node.kind == "script":
        code = node.get("code")
        if not isinstance(code, str) or not code.strip():
            raise WorkflowSpecError(f"脚本节点 {node.id} 缺少 code")
        if len(code) > MAX_SCRIPT_CODE_CHARS:
            raise WorkflowSpecError(f"脚本节点 {node.id} 的 code 不能超过 {MAX_SCRIPT_CODE_CHARS} 字符")
        runtime = node.get("runtime", "python")
        if runtime not in ("python",):
            raise WorkflowSpecError(f"脚本节点 {node.id} 的 runtime 只支持 python（当前 {runtime}）")
        timeout = node.get("timeout_seconds", 10.0)
        if (
            not isinstance(timeout, int | float)
            or isinstance(timeout, bool)
            or timeout <= 0
            or timeout > MAX_SCRIPT_TIMEOUT_SECONDS
        ):
            raise WorkflowSpecError(
                f"脚本节点 {node.id} 的 timeout_seconds 必须在 (0, {MAX_SCRIPT_TIMEOUT_SECONDS}]"
            )
        if node.get("input") is not None and not isinstance(node.get("input"), dict):
            raise WorkflowSpecError(f"脚本节点 {node.id} 的 input 必须是对象")
    elif node.kind == "http":
        _validate_http_node(node)
    elif node.kind == "form":
        _validate_form_node(node)
    elif node.kind == "delay":
        _validate_delay_node(node)
    elif node.kind == "subflow":
        if not isinstance(node.get("workflow"), str) or not node.get("workflow", "").strip():
            raise WorkflowSpecError(f"子流程节点 {node.id} 缺少 workflow（名称或 id）")
        if node.get("input") is not None and not isinstance(node.get("input"), dict):
            raise WorkflowSpecError(f"子流程节点 {node.id} 的 input 必须是对象")


def _validate_http_node(node: Node) -> None:
    method = str(node.get("method") or "GET").upper()
    if method not in HTTP_METHODS:
        raise WorkflowSpecError(f"HTTP 节点 {node.id} 的 method 必须是 {' / '.join(HTTP_METHODS)}")
    url = node.get("url")
    if not isinstance(url, str) or not url.strip():
        raise WorkflowSpecError(f"HTTP 节点 {node.id} 缺少 url")
    if len(url) > MAX_HTTP_URL_CHARS:
        raise WorkflowSpecError(f"HTTP 节点 {node.id} 的 url 不能超过 {MAX_HTTP_URL_CHARS} 字符")
    # 不含模板时就能判断协议：只允许 http / https。
    if "{{" not in url and not url.startswith(("http://", "https://")):
        raise WorkflowSpecError(f"HTTP 节点 {node.id} 的 url 只允许 http / https")
    headers = node.get("headers")
    if headers is not None:
        if not isinstance(headers, dict) or any(
            not isinstance(key, str) or not isinstance(value, str) for key, value in headers.items()
        ):
            raise WorkflowSpecError(f"HTTP 节点 {node.id} 的 headers 必须是字符串键值对")
        if len(headers) > 30:
            raise WorkflowSpecError(f"HTTP 节点 {node.id} 的 headers 不能超过 30 项")
    body = node.get("body")
    if body is not None and not isinstance(body, dict | list | str):
        raise WorkflowSpecError(f"HTTP 节点 {node.id} 的 body 必须是对象 / 数组 / 字符串")
    timeout = node.get("timeout_seconds", 10.0)
    if not isinstance(timeout, int | float) or isinstance(timeout, bool) or timeout <= 0 or timeout > 30:
        raise WorkflowSpecError(f"HTTP 节点 {node.id} 的 timeout_seconds 必须在 (0, 30]")
    max_bytes = node.get("max_response_bytes", 0)
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes < 0:
        raise WorkflowSpecError(f"HTTP 节点 {node.id} 的 max_response_bytes 必须是非负整数")


def _validate_form_node(node: Node) -> None:
    if not isinstance(node.get("ask"), str) or not node.get("ask", "").strip():
        raise WorkflowSpecError(f"表单节点 {node.id} 缺少 ask（表单说明）")
    fields = node.get("fields")
    if not isinstance(fields, list) or not fields:
        raise WorkflowSpecError(f"表单节点 {node.id} 缺少 fields")
    if len(fields) > MAX_FORM_FIELDS:
        raise WorkflowSpecError(f"表单节点 {node.id} 的字段不能超过 {MAX_FORM_FIELDS} 个")
    seen: set[str] = set()
    for item in fields:
        if not isinstance(item, dict):
            raise WorkflowSpecError(f"表单节点 {node.id} 的字段必须是对象")
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            raise WorkflowSpecError(f"表单节点 {node.id} 的字段缺少 name")
        if name in seen:
            raise WorkflowSpecError(f"表单节点 {node.id} 的字段名重复：{name}")
        seen.add(name)
        kind = item.get("type", "text")
        if kind not in FORM_FIELD_TYPES:
            raise WorkflowSpecError(f"表单节点 {node.id} 的字段 {name} 类型必须是 {' / '.join(FORM_FIELD_TYPES)}")
        if kind == "select":
            options = item.get("options")
            if not isinstance(options, list) or not options:
                raise WorkflowSpecError(f"表单节点 {node.id} 的下拉字段 {name} 需要 options")


def _validate_delay_node(node: Node) -> None:
    has_seconds = node.get("seconds") is not None
    has_until = node.get("until") is not None
    if has_seconds == has_until:
        raise WorkflowSpecError(f"延时节点 {node.id} 必须且只能写 seconds 或 until 之一")
    if has_seconds:
        seconds = node.get("seconds")
        if not isinstance(seconds, int) or isinstance(seconds, bool) or seconds < 0 or seconds > 86400:
            raise WorkflowSpecError(f"延时节点 {node.id} 的 seconds 必须在 0..86400")
    if has_until and (not isinstance(node.get("until"), str) or not node.get("until", "").strip()):
        raise WorkflowSpecError(f"延时节点 {node.id} 的 until 必须是非空字符串（ISO 时间）")


def _as_list(value: Any, *, node_id: str, key: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return list(value)
    raise WorkflowSpecError(f"节点 {node_id} 的 {key} 必须是节点 id 或 id 列表")


def _build_edges(nodes: list[Node], raw_edges: Any) -> list[Edge]:
    """把两种写法归一成边表：显式 `edges`，以及 `next` / `then` / `else` 糖。"""
    edges: list[Edge] = []
    if raw_edges is not None:
        if not isinstance(raw_edges, list):
            raise WorkflowSpecError("edges 必须是数组")
        for index, raw in enumerate(raw_edges):
            if not isinstance(raw, dict):
                raise WorkflowSpecError(f"第 {index + 1} 条边不是对象")
            source, target = raw.get("from"), raw.get("to")
            if not isinstance(source, str) or not isinstance(target, str):
                raise WorkflowSpecError(f"第 {index + 1} 条边缺少 from / to")
            port = raw.get("port")
            if port not in (None, "true", "false"):
                raise WorkflowSpecError(f"第 {index + 1} 条边的 port 只能是 true / false")
            edges.append(Edge(source=source, target=target, port=port))

    for node in nodes:
        for target in _as_list(node.get("next"), node_id=node.id, key="next"):
            edges.append(Edge(source=node.id, target=target))
        if node.kind == "branch":
            for target in _as_list(node.get("then"), node_id=node.id, key="then"):
                edges.append(Edge(source=node.id, target=target, port="true"))
            for target in _as_list(node.get("else"), node_id=node.id, key="else"):
                edges.append(Edge(source=node.id, target=target, port="false"))
    return edges


def _validate_edges(nodes: list[Node], edges: list[Edge]) -> None:
    ids = {node.id for node in nodes}
    kinds = {node.id: node.kind for node in nodes}
    for edge in edges:
        for endpoint in (edge.source, edge.target):
            if endpoint not in ids:
                raise WorkflowSpecError(f"边引用了不存在的节点：{endpoint}")
        if edge.port is not None and kinds[edge.source] != "branch":
            raise WorkflowSpecError(f"只有分支节点能有条件出边：{edge.source} 不是 branch")
        if edge.port is None and kinds[edge.source] == "branch":
            raise WorkflowSpecError(f"分支节点 {edge.source} 的出边必须写在 then / else 里")
    for node_id, kind in kinds.items():
        if kind == "branch" and not any(edge.source == node_id for edge in edges):
            raise WorkflowSpecError(f"分支节点 {node_id} 至少要有一条 then / else 出边")


def _reject_cycles(nodes: list[Node], edges: list[Edge]) -> None:
    """无环是执行器的前提：就绪判定靠「前驱全部完成」，回边会让它永远等不到。"""
    indegree = {node.id: 0 for node in nodes}
    for edge in edges:
        indegree[edge.target] += 1
    queue = [node_id for node_id, count in indegree.items() if count == 0]
    visited = 0
    while queue:
        current = queue.pop()
        visited += 1
        for edge in edges:
            if edge.source != current:
                continue
            indegree[edge.target] -= 1
            if indegree[edge.target] == 0:
                queue.append(edge.target)
    if visited != len(nodes):
        stuck = sorted(node_id for node_id, count in indegree.items() if count > 0)
        raise WorkflowSpecError(f"工作流存在环：{', '.join(stuck)}")


# ---------------------------------------------------------------------------
# 变量与条件
# ---------------------------------------------------------------------------


def _as_index(raw: str) -> Any:
    token = raw.strip()
    if len(token) >= 2 and token[0] == token[-1] and token[0] in ("'", '"'):
        return token[1:-1]
    try:
        return int(token)
    except ValueError as exc:
        raise WorkflowSpecError(f"下标不合法：{raw}") from exc


def _step(current: Any, part: str, path: str) -> Any:
    match = _PATH_PART.match(part)
    if match is None:
        raise WorkflowSpecError(f"变量路径不合法：{path}")
    name, brackets = match.group(1), match.group(2)
    if not isinstance(current, dict) or name not in current:
        raise WorkflowSpecError(f"变量不存在：{path}")
    current = current[name]
    for raw in _BRACKET.findall(brackets):
        key = _as_index(raw)
        try:
            dict_key = isinstance(current, dict) and isinstance(key, str)
            list_index = isinstance(current, list | tuple) and isinstance(key, int)
            if dict_key or list_index:
                current = current[key]
            else:
                raise KeyError(key)
        except (KeyError, IndexError, TypeError) as exc:
            raise WorkflowSpecError(f"变量下标越界或不存在：{path}") from exc
    return current


def _lookup(path: str, scope: dict[str, Any]) -> Any:
    current: Any = scope
    for part in path.split("."):
        # 历史写法允许 `.0` 直接取列表元素（{{each.items.0.word}}）
        if part.isdigit():
            index = int(part)
            if isinstance(current, list | tuple) and -len(current) <= index < len(current):
                current = current[index]
                continue
            raise WorkflowSpecError(f"变量下标越界或不存在：{path}")
        current = _step(current, part, path)
    return current


def _resolve_template(expression: str, scope: dict[str, Any]) -> Any:
    """`{{...}}` 里的内容：纯路径走查表，其它走表达式求值。"""
    expression = expression.strip()
    if _PATH_FULL.match(expression):
        return _lookup(expression, scope)
    return evaluate_value(expression, scope)


def resolve(value: Any, scope: dict[str, Any]) -> Any:
    """解析模板：整串是变量/表达式时保留类型，混在文本里时转字符串。"""
    if isinstance(value, str):
        full = _VAR_FULL.match(value)
        if full:
            return _resolve_template(full.group(1), scope)

        def replace(match: re.Match[str]) -> str:
            resolved = _resolve_template(match.group(1), scope)
            if isinstance(resolved, dict | list):
                return json.dumps(resolved, ensure_ascii=False)
            return str(resolved)

        return _VAR_ANY.sub(replace, value)
    if isinstance(value, dict):
        return {key: resolve(item, scope) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve(item, scope) for item in value]
    return value


_ALLOWED_NODES = (
    ast.Expression,
    ast.BoolOp,
    ast.UnaryOp,
    ast.Compare,
    ast.Constant,
    ast.BinOp,
    ast.List,
    ast.Tuple,
    ast.Dict,
    # repr() 出来的字面量会带 Load 上下文，不放行就会被当成非法节点
    ast.Load,
    # 表达式增强：变量、字段、下标、白名单函数、三元
    ast.Name,
    ast.Attribute,
    ast.Subscript,
    ast.Call,
    ast.IfExp,
)
_ALLOWED_OPS = (
    ast.And,
    ast.Or,
    ast.Not,
    ast.USub,
    ast.UAdd,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.In,
    ast.NotIn,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Mod,
)


_MAX_EXPRESSION_CHARS = 2000

# 白名单纯函数。名字是 DSL 的一部分，不要随便改；`startsWith` / `endsWith`
# 用驼峰是为了和前端常见写法一致（snake_case 版本也保留）。
_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "len": len,
    "contains": lambda haystack, needle: needle in haystack,
    "startsWith": lambda text, prefix: str(text).startswith(str(prefix)),
    "startswith": lambda text, prefix: str(text).startswith(str(prefix)),
    "endsWith": lambda text, suffix: str(text).endswith(str(suffix)),
    "endswith": lambda text, suffix: str(text).endswith(str(suffix)),
    "lower": lambda value: str(value).lower(),
    "upper": lambda value: str(value).upper(),
    "trim": lambda value: str(value).strip(),
    "slice": lambda value, start, end=None: value[start:end],
    "join": lambda values, sep="": str(sep).join(str(item) for item in values),
    "split": lambda text, sep=None: str(text).split(sep),
    "int": int,
    "float": float,
    "str": str,
    "abs": abs,
    "min": min,
    "max": max,
    "sum": sum,
}

# 方法式调用只放行这些；底层仍是纯函数，不碰 IO。
_METHODS: dict[str, Callable[..., Any]] = {
    "contains": lambda value, needle: needle in value,
    "startsWith": lambda value, prefix: str(value).startswith(str(prefix)),
    "endsWith": lambda value, suffix: str(value).endswith(str(suffix)),
    "lower": lambda value: str(value).lower(),
    "upper": lambda value: str(value).upper(),
    "trim": lambda value: str(value).strip(),
    "split": lambda value, sep=None: str(value).split(sep),
    "join": lambda value, items: str(value).join(str(item) for item in items),
    "get": lambda value, key, default=None: value.get(key, default),
    "keys": lambda value: list(value.keys()),
    "values": lambda value: list(value.values()),
}


def _literalize(expression: str, scope: dict[str, Any]) -> str:
    """把 `{{...}}` 换成一个字面量，再交给 AST 求值。

    这样既保留了原有 `{{input.count}} > 0` 的写法，又允许
    `len(items) > 3`、`result.answer.contains('退款')` 这类裸变量表达式。
    """

    def replace(match: re.Match[str]) -> str:
        return repr(_resolve_template(match.group(1), scope))

    return _VAR_ANY.sub(replace, expression)


def evaluate_value(expression: str, scope: dict[str, Any]) -> Any:
    """求值并返回原始类型。失败一律抛 `WorkflowSpecError`（422）。"""
    expression = str(expression or "").strip()
    if not expression:
        raise WorkflowSpecError("表达式为空")
    if len(expression) > _MAX_EXPRESSION_CHARS:
        raise WorkflowSpecError(f"表达式不能超过 {_MAX_EXPRESSION_CHARS} 字符")
    literalized = _literalize(expression, scope)
    try:
        tree = ast.parse(literalized, mode="eval")
    except (SyntaxError, ValueError) as exc:
        raise WorkflowSpecError(f"表达式不合法：{expression}") from exc
    if not isinstance(tree, ast.Expression):
        raise WorkflowSpecError(f"表达式不合法：{expression}")
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES + _ALLOWED_OPS):
            raise WorkflowSpecError(f"表达式不支持 {type(node).__name__}：{expression}")
    try:
        return _eval_node(tree.body, scope)
    except WorkflowSpecError:
        raise
    except (TypeError, ValueError, KeyError, IndexError, ZeroDivisionError) as exc:
        raise WorkflowSpecError(f"表达式求值失败：{expression}（{exc}）") from exc


def evaluate(expression: str, scope: dict[str, Any]) -> bool:
    """条件求值：返回真/假。"""
    return bool(evaluate_value(expression, scope))


def _eval_node(node: ast.AST, scope: dict[str, Any]) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        name = node.id
        if name.startswith("_"):
            raise WorkflowSpecError(f"表达式里不支持使用名称：{name}")
        if name in scope:
            return scope[name]
        raise WorkflowSpecError(f"表达式里的变量不存在：{name}")
    if isinstance(node, ast.Attribute):
        base = _eval_node(node.value, scope)
        if node.attr.startswith("_"):
            raise WorkflowSpecError("表达式里不支持私有属性访问")
        if isinstance(base, dict) and node.attr in base:
            # 对象字段访问：对 JSON 数据等价于取键
            return base[node.attr]
        raise WorkflowSpecError(f"不支持的属性访问：.{node.attr}（对象字段请用下标或先取值）")
    if isinstance(node, ast.Subscript):
        base = _eval_node(node.value, scope)
        key = _eval_node(node.slice, scope)
        return base[key]
    if isinstance(node, ast.Call):
        args = [_eval_node(arg, scope) for arg in node.args]
        if node.keywords:
            raise WorkflowSpecError("表达式里的函数不支持关键字参数")
        if isinstance(node.func, ast.Name):
            function = _FUNCTIONS.get(node.func.id)
            if function is None:
                raise WorkflowSpecError(f"表达式里不支持的函数：{node.func.id}")
            return function(*args)
        if isinstance(node.func, ast.Attribute):
            receiver = _eval_node(node.func.value, scope)
            method = _METHODS.get(node.func.attr)
            if method is None:
                raise WorkflowSpecError(f"表达式里不支持的方法：.{node.func.attr}")
            return method(receiver, *args)
        raise WorkflowSpecError("表达式里不支持的调用形式")
    if isinstance(node, ast.IfExp):
        return _eval_node(node.body, scope) if _eval_node(node.test, scope) else _eval_node(node.orelse, scope)
    if isinstance(node, ast.BoolOp):
        values = [_eval_node(value, scope) for value in node.values]
        return all(values) if isinstance(node.op, ast.And) else any(values)
    if isinstance(node, ast.UnaryOp):
        operand = _eval_node(node.operand, scope)
        if isinstance(node.op, ast.Not):
            return not operand
        if isinstance(node.op, ast.USub):
            return -operand
        return +operand
    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, scope)
        for op, comparator in zip(node.ops, node.comparators, strict=False):
            right = _eval_node(comparator, scope)
            if not _compare(op, left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.BinOp):
        left, right = _eval_node(node.left, scope), _eval_node(node.right, scope)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        return left % right
    if isinstance(node, ast.List):
        return [_eval_node(item, scope) for item in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_eval_node(item, scope) for item in node.elts)
    if isinstance(node, ast.Dict):
        # `{**x}` 的 key 是 None：不支持字典展开，显式拒绝。
        # 逐项判断而不是 `any(...)`，否则类型检查无法把 key 收窄成 AST。
        pairs: dict[Any, Any] = {}
        for key, value in zip(node.keys, node.values, strict=False):
            if key is None:
                raise WorkflowSpecError("表达式里不支持字典展开（**）")
            pairs[_eval_node(key, scope)] = _eval_node(value, scope)
        return pairs
    raise WorkflowSpecError(f"表达式里有不支持的写法：{type(node).__name__}")


def _compare(op: ast.cmpop, left: Any, right: Any) -> bool:
    if isinstance(op, ast.Eq):
        return left == right
    if isinstance(op, ast.NotEq):
        return left != right
    if isinstance(op, ast.Lt):
        return left < right
    if isinstance(op, ast.LtE):
        return left <= right
    if isinstance(op, ast.Gt):
        return left > right
    if isinstance(op, ast.GtE):
        return left >= right
    if isinstance(op, ast.In):
        return left in right
    return left not in right


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------


def to_mermaid(spec: WorkflowSpec) -> str:
    """把节点图渲染成 mermaid。只读、零依赖，能贴进文档和审计报告。"""
    lines = ["flowchart TD"]
    shapes = {
        "agent": ('["', '"]'),
        "tool": ('["', '"]'),
        "branch": ('{"', '"}'),
        "loop": ('[["', '"]]'),
        "approval": ('(["', '"])'),
        "script": ('[["', '"]]'),
        "http": ('["', '"]'),
        "form": ('(["', '"])'),
        "delay": ('["', '"]'),
        "subflow": ('[["', '"]]'),
        "noop": ('("', '")'),
    }
    for node in spec.nodes:
        left, right = shapes[node.kind]
        text = node.label().replace('"', "'")
        lines.append(f"    n_{node.id}{left}{node.id}: {text}{right}")
    for edge in spec.edges:
        label = f'|"{edge.port}"|' if edge.port else ""
        lines.append(f"    n_{edge.source} -->{label} n_{edge.target}")
    return "\n".join(lines)


__all__ = [
    "DEFAULT_PORT",
    "FORM_FIELD_TYPES",
    "HTTP_METHODS",
    "MAX_FORM_FIELDS",
    "MAX_HTTP_URL_CHARS",
    "MAX_LOOP_ITERATIONS",
    "MAX_NODES",
    "MAX_SCRIPT_CODE_CHARS",
    "MAX_SCRIPT_TIMEOUT_SECONDS",
    "NODE_KINDS",
    "Edge",
    "Node",
    "WorkflowSpec",
    "WorkflowSpecError",
    "evaluate",
    "evaluate_value",
    "load",
    "parse_text",
    "resolve",
    "to_mermaid",
]
