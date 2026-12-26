"""任务树：把模型给出的多层拆解规范化成可安全执行的层级结构。

模型返回的层级 JSON 完全不可信：字段可能缺失、类型可能错、id 可能重复、
依赖可能指向不存在的节点或者成环，层级深度和节点总数也可能超出预算。
这一层只做**纯数据规范化**：不落库、不调模型、不写文件，也不抛异常——
任何畸形输入都收敛成结构化结果（error / truncated_depth / truncated_nodes），
让上层自己决定是回头让模型重画、还是降级成单步执行。

几个刻意的取舍：

* **进度按叶子口径统计**。父节点只是分组，重复计数会让百分比虚高；
  父节点的状态由子节点汇总（子节点全 done → done；有 blocked → blocked；否则 pending）。
* **依赖环不丢弃树**。环只标 error，树照样返回：上层可以选择展示给用户看，
  也可以自己决定怎么收敛，而不是拿一棵空树回去。
* **截断先于一切**。深度和节点数是硬预算，先序截断并留下标记，
  让调用方知道拿到的树是完整的、而不是模型本来只想给这么多。
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Final, cast

#: 节点标题上限
MAX_TITLE: Final = 200
#: 单条完成条件上限
MAX_CRITERION: Final = 200
#: 单个节点最多保留的完成条件条数
MAX_CRITERIA: Final = 8
#: 节点 id 上限（依赖引用同一个上限，两边截断后才对得上）
MAX_ID: Final = 120
#: 合法状态
STATUSES: Final = ("pending", "running", "done", "blocked")
#: 摘要文本上限
MAX_DESCRIBE: Final = 2000
#: 防御性上限：畸形树可能出现自引用，遍历必须有硬边界
MAX_WALK_NODES: Final = 1000
#: 防御性上限：状态汇总递归深度
MAX_STATUS_DEPTH: Final = 32


def _as_text(value: object) -> str:
    """把任意值收敛成去掉首尾空白的字符串；非字符串返回空串。"""
    return value.strip() if isinstance(value, str) else ""


def _as_mapping(value: object) -> dict[str, object] | None:
    """把任意值收敛成字符串键的字典；不是字典返回 None。"""
    if not isinstance(value, dict):
        return None
    return cast("dict[str, object]", value)


def _as_list(value: object) -> list[object]:
    """把任意值收敛成列表；不是列表返回空列表。"""
    if isinstance(value, list):
        return cast("list[object]", value)
    return []


def _text_list(value: object) -> list[str]:
    """把任意值收敛成去重后的非空字符串列表。"""
    raw: list[object] = []
    if isinstance(value, str):
        raw = [value]
    elif isinstance(value, list):
        raw = cast("list[object]", value)
    out: list[str] = []
    for item in raw:
        text = _as_text(item)
        if text and text not in out:
            out.append(text)
    return out


def _child_nodes(node: dict[str, object]) -> list[dict[str, object]]:
    """取出子节点列表；结构不对时返回空列表。"""
    out: list[dict[str, object]] = []
    for item in _as_list(node.get("children")):
        mapping = _as_mapping(item)
        if mapping is not None:
            out.append(mapping)
    return out


def _status_of(node: dict[str, object]) -> str:
    """节点自身状态；不认识的值归一到 pending。"""
    value = _as_text(node.get("status")).lower()
    return value if value in STATUSES else "pending"


def _criteria(value: object) -> list[str]:
    """完成条件：去重、截断、最多保留 MAX_CRITERIA 条。"""
    out: list[str] = []
    for item in _text_list(value):
        text = item[:MAX_CRITERION]
        if text and text not in out:
            out.append(text)
    return out[:MAX_CRITERIA]


def _effective_status(node: dict[str, object], depth: int = 0) -> str:
    """有效状态：有子节点时按子节点汇总，否则就是节点自身状态。"""
    if depth > MAX_STATUS_DEPTH:
        return "pending"
    children = _child_nodes(node)
    if not children:
        return _status_of(node)
    statuses = [_effective_status(child, depth + 1) for child in children]
    if "blocked" in statuses:
        return "blocked"
    if all(status == "done" for status in statuses):
        return "done"
    return "pending"


def _walk(
    tree: dict[str, object],
) -> Iterator[tuple[dict[str, object], int, str, list[dict[str, object]]]]:
    """先序遍历，返回 (节点, 深度, 父 id, 祖先链)。"""
    stack: list[tuple[dict[str, object], int, str, list[dict[str, object]]]] = [(tree, 0, "", [])]
    visited = 0
    while stack and visited < MAX_WALK_NODES:
        node, depth, parent_id, ancestors = stack.pop()
        visited += 1
        yield node, depth, parent_id, ancestors
        for child in reversed(_child_nodes(node)):
            stack.append((child, depth + 1, _as_text(node.get("id")), [*ancestors, node]))


def _empty_tree(error: str) -> dict[str, object]:
    """结构不可用时的安全返回：字段齐全、内容为空。"""
    return {
        "id": "",
        "title": "",
        "status": "pending",
        "depends_on": [],
        "criteria": [],
        "children": [],
        "truncated_depth": False,
        "truncated_nodes": False,
        "error": error,
    }


@dataclass
class _Normalizer:
    """规范化过程中的计数器与截断标记。"""

    max_depth: int
    max_nodes: int
    used_ids: set[str] = field(default_factory=set)
    count: int = 0
    generated: int = 0
    truncated_depth: bool = False
    truncated_nodes: bool = False

    def unique_id(self, raw: object) -> str:
        """分配唯一 id：缺失时自动生成，重名时加 -2、-3 后缀。"""
        candidate = _as_text(raw)[:MAX_ID]
        if not candidate:
            self.generated += 1
            candidate = f"n{self.generated}"
        base = candidate
        suffix = 2
        while candidate in self.used_ids:
            candidate = f"{base}-{suffix}"
            suffix += 1
        self.used_ids.add(candidate)
        return candidate

    def children(self, value: object, depth: int) -> list[dict[str, object]]:
        """规范化子节点；深度或节点数超限时按先序截断。"""
        out: list[dict[str, object]] = []
        for item in _as_list(value):
            mapping = _as_mapping(item)
            if mapping is None:
                continue
            if depth + 1 > self.max_depth:
                # 被截断的那一层保留，它自己的 children 清空
                self.truncated_depth = True
                continue
            if self.count >= self.max_nodes:
                self.truncated_nodes = True
                continue
            self.count += 1
            out.append(self.node(mapping, depth + 1))
        return out

    def node(self, raw: dict[str, object], depth: int) -> dict[str, object]:
        """规范化单个节点（依赖在全树 id 齐了之后统一修剪）。"""
        node_id = self.unique_id(raw.get("id"))
        return {
            "id": node_id,
            "title": _as_text(raw.get("title"))[:MAX_TITLE] or node_id,
            "status": _status_of(raw),
            "depends_on": [item[:MAX_ID] for item in _text_list(raw.get("depends_on"))],
            "criteria": _criteria(raw.get("criteria")),
            "children": self.children(raw.get("children"), depth),
        }


def _coerce_tree(payload: object) -> dict[str, object] | None:
    """把入参收敛成字典；不是字典（或 JSON 解析失败）返回 None。"""
    data: object = payload
    if isinstance(data, str):
        text = data.strip()
        if not text:
            return None
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            return None
    return _as_mapping(data)


def _prune_dependencies(root: dict[str, object]) -> None:
    """丢弃不存在或指向自身的依赖（就地修改，只在 parse_tree 内部使用）。"""
    nodes = [node for node, _depth, _parent, _ancestors in _walk(root)]
    known = {_as_text(node.get("id")) for node in nodes}
    for node in nodes:
        node_id = _as_text(node.get("id"))
        deps = [dep for dep in _text_list(node.get("depends_on")) if dep in known and dep != node_id]
        node["depends_on"] = deps


def _has_cycle(root: dict[str, object]) -> bool:
    """把 depends_on 当成有向边做 DFS，检测是否存在依赖环。"""
    graph: dict[str, list[str]] = {}
    for node, _depth, _parent, _ancestors in _walk(root):
        node_id = _as_text(node.get("id"))
        graph.setdefault(node_id, [])
    known = set(graph)
    for node, _depth, _parent, _ancestors in _walk(root):
        node_id = _as_text(node.get("id"))
        graph[node_id] = [dep for dep in _text_list(node.get("depends_on")) if dep in known]
    white, gray, black = 0, 1, 2
    color: dict[str, int] = dict.fromkeys(graph, white)
    for start in graph:
        if color[start] != white:
            continue
        color[start] = gray
        stack: list[tuple[str, int]] = [(start, 0)]
        while stack:
            node_id, index = stack[-1]
            deps = graph.get(node_id, [])
            if index < len(deps):
                stack[-1] = (node_id, index + 1)
                nxt = deps[index]
                if nxt not in graph:
                    continue
                if color[nxt] == gray:
                    return True
                if color[nxt] == white:
                    color[nxt] = gray
                    stack.append((nxt, 0))
            else:
                color[node_id] = black
                stack.pop()
    return False


def parse_tree(payload: object, *, max_depth: int = 4, max_nodes: int = 60) -> dict[str, object]:
    """把模型返回的任务树规范化成安全结构。

    payload 可以是字典、JSON 字符串或 None；不是字典（或 JSON 解析失败）时
    返回 error="invalid_shape" 的空树。深度超限时截断并置 truncated_depth，
    节点总数超限时按先序截断并置 truncated_nodes，存在依赖环时置
    error="dependency_cycle" 但**照样返回规范化后的树**。
    """
    data = _coerce_tree(payload)
    if data is None:
        return _empty_tree("invalid_shape")
    normalizer = _Normalizer(max_depth=max(0, max_depth), max_nodes=max(1, max_nodes))
    normalizer.count = 1  # 根节点也占一个名额
    root = normalizer.node(data, 0)
    # 根节点是整个任务，不能依赖自己的子树
    root["depends_on"] = []
    _prune_dependencies(root)
    root["truncated_depth"] = normalizer.truncated_depth
    root["truncated_nodes"] = normalizer.truncated_nodes
    root["error"] = "dependency_cycle" if _has_cycle(root) else ""
    return root


def flatten(tree: dict[str, object]) -> list[dict[str, object]]:
    """先序展开所有节点（含根），每项带 id / title / status / depth / parent_id。"""
    out: list[dict[str, object]] = []
    for node, depth, parent_id, _ancestors in _walk(tree):
        out.append(
            {
                "id": _as_text(node.get("id")),
                "title": _as_text(node.get("title")),
                "status": _status_of(node),
                "depth": depth,
                "parent_id": parent_id,
                "depends_on": _text_list(node.get("depends_on")),
            }
        )
    return out


def rollup(tree: dict[str, object]) -> dict[str, int]:
    """按叶子口径汇总进度：父节点只汇总，不重复计数。"""
    done = running = pending = blocked = 0
    total = 0
    for node, _depth, _parent, _ancestors in _walk(tree):
        if _child_nodes(node) or not _as_text(node.get("id")):
            continue
        total += 1
        status = _effective_status(node)
        if status == "done":
            done += 1
        elif status == "running":
            running += 1
        elif status == "blocked":
            blocked += 1
        else:
            pending += 1
    percent = round(done / total * 100) if total else 0
    return {
        "total": total,
        "done": done,
        "running": running,
        "pending": pending,
        "blocked": blocked,
        "percent": percent,
    }


def ready_nodes(tree: dict[str, object]) -> list[str]:
    """返回现在就能开始的叶子节点 id（先序，顺序稳定）。

    只有状态为 pending 的叶子算就绪：已经 done 的不用做，running 的已经在做，
    blocked 的做不了。除自身依赖外，祖先节点的依赖也会一并继承——
    父任务的前置没完成，子任务就不该先动。
    """
    statuses: dict[str, str] = {}
    for node, _depth, _parent, _ancestors in _walk(tree):
        statuses[_as_text(node.get("id"))] = _effective_status(node)
    out: list[str] = []
    for node, _depth, _parent, ancestors in _walk(tree):
        if _child_nodes(node):
            continue
        node_id = _as_text(node.get("id"))
        if not node_id or statuses.get(node_id, "pending") != "pending":
            continue
        deps = _text_list(node.get("depends_on"))
        for ancestor in ancestors:
            deps.extend(_text_list(ancestor.get("depends_on")))
        if all(statuses.get(dep, "pending") == "done" for dep in deps):
            out.append(node_id)
    return out


def _fit(lines: list[str], budget: int) -> str:
    """在长度预算内保留尽可能多的完整行。"""
    if budget <= 0:
        return ""
    out: list[str] = []
    used = 0
    for line in lines:
        extra = len(line) + (1 if out else 0)
        if used + extra > budget:
            break
        out.append(line)
        used += extra
    if not out and lines:
        return lines[0][:budget].rstrip()
    return "\n".join(out)


def describe(tree: dict[str, object]) -> str:
    """生成给模型看的中文摘要：逐节点列出状态，末尾给汇总。"""
    counts = rollup(tree)
    summary = f"共 {counts['total']} 项，已完成 {counts['done']} 项"
    lines: list[str] = []
    for counter, (node, depth, _parent, _ancestors) in enumerate(_walk(tree), 1):
        title = _as_text(node.get("title")).replace("\n", " ").replace("\r", " ").strip()
        lines.append(f"{'  ' * depth}{counter}. [{_effective_status(node)}] {title}")
    body = _fit(lines, MAX_DESCRIBE - len(summary) - 1)
    return f"{body}\n{summary}" if body else summary
