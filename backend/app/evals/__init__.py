"""评测与回归：数据集 + 执行器 + 断言。

这里还放着评测 Agent 的命名约定（`EVAL_AGENT_PREFIX`）。它不是 runner 的私事：
产品侧（Agent 列表默认过滤、空租户要不要建默认 Agent）也要认这条约定，
所以放在包入口，避免 runner 与 API 各写一份字符串。
"""

from __future__ import annotations

EVAL_AGENT_PREFIX = "eval:"


def is_eval_agent_name(name: str | None) -> bool:
    """名字是否属于评测自动创建的 Agent。"""
    return name is not None and name.startswith(EVAL_AGENT_PREFIX)


def eval_agent_name(suite: str, case: str) -> str:
    """评测用例对应的 Agent 名：`eval:<套件>:<用例>`。

    套件名与用例名都来自仓库里的 JSON，不做转义；Agent 名有 120 字符上限，
    超长的用例名会被创建接口拒绝（那是用例数据的问题，不该在命名处吞掉）。
    """
    return f"{EVAL_AGENT_PREFIX}{suite}:{case}"
