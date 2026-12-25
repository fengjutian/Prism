import re

from .metadata import SEARCH_ALIASES

_TOKEN_RE = re.compile(r"[A-Za-z0-9]+|[\u4e00-\u9fff]+")
_NAME_WEIGHT = 3
_DESCRIPTION_WEIGHT = 1


def _tokens(text: str) -> set[str]:
    found: set[str] = set()
    for token in _TOKEN_RE.findall(text or ""):
        if "\u4e00" <= token[0] <= "\u9fff":
            found.update(ch for ch in token if "\u4e00" <= ch <= "\u9fff")
        elif len(token) >= 2:
            found.add(token.lower())
    return found


def score(query: str, name: str, description: str = "") -> int:
    """名字命中权重 3、描述命中权重 1。"""
    wanted = _tokens(query)
    if not wanted:
        return 0
    name = name.lower()
    normalized = " ".join(query.lower().split())
    if name == normalized:
        return 1000
    intent = any(phrase in normalized for phrase in SEARCH_ALIASES.get(name, ()))
    name_hits = len(wanted & _tokens(name))
    description_hits = len(wanted & _tokens(description))
    return name_hits * _NAME_WEIGHT + description_hits * _DESCRIPTION_WEIGHT + (20 if intent else 0)
