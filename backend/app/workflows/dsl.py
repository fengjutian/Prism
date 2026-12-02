"""工作流 DSL：解析、校验、拓扑关系、变量与条件求值、图渲染。

## 为什么是一份声明而不是一堆 if

工作流的价值在于「同一件事跑第二遍还是同一个形状」。所以定义必须是**数据**：
存得进数据库、比得了 diff、校验得了引用。这里的 `WorkflowSpec` 就是这份数据。

## 六个节点 + 一个图语义

节点只描述「做什么」：`agent` / `tool` / `branch` / `loop` / `approval` / `noop`。
**并行不设专门节点**——一个节点出两条边就是并行，一个节点进两条边就是汇聚
（所有前驱都完成才就绪）。少一种节点，少一类 bug。

## 变量：`{{path}}`

`{{input.query}}`、`{{nodes.fetch.text}}`（也可以简写 `{{fetch.text}}`）、
`{{item}}`（循环体里当前元素）、`{{index}}`。整串是变量时返回**原始类型**，
混在文本里时做字符串替换——否则 `{{count}} > 0` 这种比较会把数字变成字符串。

## 边界

条件表达式只支持比较与布尔运算，不支持函数调用、属性访问、下标赋值。
原因不是懒：表达式一旦图灵完备，工作流就变成了脚本，审计与重试都没法做。
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass, field
from typing import Any

from app.core.errors import AppError, ErrorCode

NODE_KINDS = ("agent", "tool", "branch", "loop", "approval", "noop")
# 这些节点跑完只有一条默认出边
DEFAULT_PORT = "out"
MAX_NODES = 50
MAX_LOOP_ITERATIONS = 50

_VAR_FULL = re.compile(r"^\{\{\s*([A-Za-z_][\w.\[\]]*)\s*\}\}$")
_VAR_ANY = re.compile(r"\{\{\s*([A-Za-z_][\w.\[\]]*)\s*\}\}")


class WorkflowSpecError(AppError):
    """定义不合法。422 而不是 500：这是调用方的输入问题。"""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            ErrorCode.VALIDATION_ERROR,
            message,
            status_code=422,
            details=details,
        )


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
                {"id": node.id, "kind": node.kind, **{
                    key: value
                    for key, value in node.spec.items()
                    if key not in ("next", "then", "else")
                }}
                for node in self.nodes
            ],
            "edges": [edge.as_dict() for edge in self.edges],
        }
        if self.output is not None:
            payload["output"] = self.output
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
            raise WorkflowSpecError(
                f"节点 {node_id} 的 kind 未知：{kind}（支持 {' / '.join(NODE_KINDS)}）"
            )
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

    return WorkflowSpec(
        name=str(spec.get("name") or "未命名工作流"),
        nodes=tuple(nodes),
        edges=tuple(edges),
        output=output,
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
            import yaml
        except ImportError as exc:  # pragma: no cover - requirements 里已固定 PyYAML
            raise WorkflowSpecError("YAML 写法需要安装 PyYAML") from exc
        try:
            parsed = yaml.safe_load(stripped)
        except yaml.YAMLError as exc:
            raise WorkflowSpecError(f"YAML 解析失败：{exc}") from exc
    if not isinstance(parsed, dict):
        raise WorkflowSpecError("工作流定义必须是对象（含 nodes / edges）")
    return parsed


def _validate_node(node: Node) -> None:
    if node.kind == "agent":
        if not node.get("agent"):
            raise WorkflowSpecError(f"节点 {node.id} 缺少 agent（agent id 或名称）")
        if not isinstance(node.get("prompt"), str) or not node.get("prompt", "").strip():
            raise WorkflowSpecError(f"节点 {node.id} 缺少 prompt")
        session = node.get("session", "own")
        if session not in ("own", "shared"):
            raise WorkflowSpecError(
                f"节点 {node.id} 的 session 只能是 own（默认，独立会话）"
                "或 shared（同一次执行内共用会话）"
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
            raise WorkflowSpecError(
                f"循环节点 {node.id} 的 step.kind 只支持 agent / tool / noop，不支持嵌套循环"
            )
        _validate_node(Node(id=f"{node.id}.step", kind=step_kind, spec=step))
        limit = node.get("max")
        if limit is not None:
            if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
                raise WorkflowSpecError(f"循环节点 {node.id} 的 max 必须是正整数")
            if limit > MAX_LOOP_ITERATIONS:
                raise WorkflowSpecError(
                    f"循环节点 {node.id} 的 max 不能超过 {MAX_LOOP_ITERATIONS}"
                )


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
            raise WorkflowSpecError(
                f"只有分支节点能有条件出边：{edge.source} 不是 branch"
            )
        if edge.port is None and kinds[edge.source] == "branch":
            raise WorkflowSpecError(
                f"分支节点 {edge.source} 的出边必须写在 then / else 里"
            )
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


def _lookup(path: str, scope: dict[str, Any]) -> Any:
    parts = path.split(".")
    current: Any = scope
    for part in parts:
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list | tuple) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            raise WorkflowSpecError(f"变量不存在：{path}")
    return current


def resolve(value: Any, scope: dict[str, Any]) -> Any:
    """解析模板：整串是变量时保留类型，混在文本里时转字符串。"""
    if isinstance(value, str):
        full = _VAR_FULL.match(value)
        if full:
            return _lookup(full.group(1), scope)

        def replace(match: re.Match[str]) -> str:
            resolved = _lookup(match.group(1), scope)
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


def evaluate(expression: str, scope: dict[str, Any]) -> bool:
    """求值为真/假。变量先替换成字面量，再走白名单 AST 求值。"""
    substituted = _VAR_ANY.sub(
        lambda match: repr(_lookup(match.group(1), scope)), expression
    )
    try:
        tree = ast.parse(substituted, mode="eval")
    except SyntaxError as exc:
        raise WorkflowSpecError(f"条件不合法：{expression}") from exc
    for node in ast.walk(tree):
        if not isinstance(node, _ALLOWED_NODES + _ALLOWED_OPS):
            raise WorkflowSpecError(
                f"条件只支持比较和布尔运算，不支持 {type(node).__name__}：{expression}"
            )
    return bool(_eval_node(tree.body))


def _eval_node(node: ast.AST) -> Any:
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.BoolOp):
        values = [_eval_node(value) for value in node.values]
        return all(values) if isinstance(node.op, ast.And) else any(values)
    if isinstance(node, ast.UnaryOp):
        operand = _eval_node(node.operand)
        if isinstance(node.op, ast.Not):
            return not operand
        if isinstance(node.op, ast.USub):
            return -operand
        return +operand
    if isinstance(node, ast.Compare):
        left = _eval_node(node.left)
        for op, comparator in zip(node.ops, node.comparators, strict=False):
            right = _eval_node(comparator)
            if not _compare(op, left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.BinOp):
        left, right = _eval_node(node.left), _eval_node(node.right)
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
        return [_eval_node(item) for item in node.elts]
    if isinstance(node, ast.Tuple):
        return tuple(_eval_node(item) for item in node.elts)
    if isinstance(node, ast.Dict):
        return {
            _eval_node(key): _eval_node(value)
            for key, value in zip(node.keys, node.values, strict=False)
        }
    raise WorkflowSpecError(f"条件里有不支持的写法：{type(node).__name__}")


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
        "noop": ('("', '")'),
    }
    for node in spec.nodes:
        left, right = shapes[node.kind]
        text = node.label().replace('"', "'")
        lines.append(f'    n_{node.id}{left}{node.id}: {text}{right}')
    for edge in spec.edges:
        label = f'|"{edge.port}"|' if edge.port else ""
        lines.append(f"    n_{edge.source} -->{label} n_{edge.target}")
    return "\n".join(lines)
