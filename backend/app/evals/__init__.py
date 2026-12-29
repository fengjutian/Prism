"""评测名称仅供展示。Agent 来源由持久化的 source 字段决定。"""

from __future__ import annotations

EVAL_AGENT_PREFIX = "eval:"


def eval_agent_name(suite: str, case: str) -> str:
    """评测用例对应的 Agent 名：`eval:<套件>:<用例>`。

    套件名与用例名都来自仓库里的 JSON，不做转义；Agent 名有 120 字符上限，
    超长的用例名会被创建接口拒绝（那是用例数据的问题，不该在命名处吞掉）。
    """
    return f"{EVAL_AGENT_PREFIX}{suite}:{case}"
