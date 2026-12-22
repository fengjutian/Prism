"""校验文档与实现的一致性（可进 CI）。

背景：一次合并把「已实现」的功能吞掉了——代码没了、测试没了、文档也没了，
而 roadmap 与接口契约照旧写着「已实现」。没有机器校验，这种漂移能悄无声息地
活很久，而且每次都有人重新发现一遍。

检查项：

1. **坏链接**：`docs/**/*.md` 里的相对 md 链接必须指向真实文件。
2. **契约端点**：`docs/api-contract.md` 写出的 `METHOD /path` 必须真的注册在应用里。
3. **事件类型**：契约列出的事件类型必须真的被发出。
4. **文档索引**：`docs/features/**/*.md` 必须都在功能索引里，索引里的链接必须存在。
5. **代码引用**：文档里以 `path/to/file.ext` 形式引用的代码位置必须真的存在。

用法：

    python scripts/check_docs_contract.py            # 打印问题清单
    python scripts/check_docs_contract.py --quiet    # 只在有问题时输出

有问题时退出码为 1。
"""

from __future__ import annotations

import argparse
import re
import sys
from functools import partial
from importlib import import_module
from pathlib import Path

_load_main = partial(import_module, "app.main")


ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
DOCS = ROOT / "docs"
CONTRACT = DOCS / "api-contract.md"
FEATURES_INDEX = DOCS / "features" / "README.md"

# 代码引用的候选根目录：文档里 `api/routes.py` 与 `backend/app/api/routes.py` 都合法
CODE_BASES = (ROOT, BACKEND, BACKEND / "app", ROOT / "rust-executor", ROOT / "frontend")

# 只检查**能确定是本仓路径**的引用：带仓库根目录前缀的（`backend/...`）。
# 排除的是：对标对象（Octop）的路径（`infra/...`、`api/routers/...`）、
# 裸形式（`services/conversations/context.py`，仓库里没有这个目录）与示例文件名
# （`plugin.json`、`SKILL.md`）——它们要么指向外部仓库，要么没有唯一解，
# 硬查只会制造噪音。
CODE_REF_PREFIXES = (
    "backend/",
    "frontend/",
    "rust-executor/",
    "scripts/",
    "docs/",
    ".github/",
)

MARKDOWN_LINK = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
ENDPOINT = re.compile(
    r"`(?P<method>GET|POST|PUT|PATCH|DELETE)\s+(?P<path>/[^`?\s]*)(?:\?[^`]*)?`"
)
EVENT_LIST = re.compile(r"事件类型：(.+?)。", re.S)
BACKTICK_NAME = re.compile(r"`([a-z][a-z0-9_.]*)`")
CODE_REF = re.compile(r"`([\w./\\-]+\.(?:py|ts|tsx|rs|md|yml|yaml|toml|json|sql|sh|ps1|css))`")

# 事件类型的两种发出方式：recorder.event("x") 与直接构造 RunEvent(type="x")
EVENT_EMIT = re.compile(r"\.event\(\s*\"([a-z][a-z0-9_.]*)\"|\bevent=\"([a-z][a-z0-9_.]*)\"")
EVENT_TYPE_FIELD = re.compile(r"\btype=\"([a-z][a-z0-9_.]*)\"")


def normalize_path(path: str) -> str:
    """把路径参数名归一化：`{id}` 与 `{base_id}` 视为同一个端点。"""
    return re.sub(r"\{[^}]+\}", "{}", path)


def iter_docs() -> list[Path]:
    return sorted(DOCS.rglob("*.md"))


# ---------------------------------------------------------------------------
# 1. 坏链接
# ---------------------------------------------------------------------------


def check_links() -> list[str]:
    problems: list[str] = []
    for doc in iter_docs():
        text = doc.read_text(encoding="utf-8")
        for target in MARKDOWN_LINK.findall(text):
            target = target.strip()
            if not target or target.startswith(("http://", "https://", "#", "mailto:")):
                continue
            path_part = target.split("#", 1)[0]
            if not path_part.endswith(".md"):
                continue
            resolved = (doc.parent / path_part).resolve()
            if not resolved.exists():
                problems.append(f"{doc.relative_to(ROOT)}: 链接指向不存在的文件 {target}")
    return problems


# ---------------------------------------------------------------------------
# 2. 契约端点
# ---------------------------------------------------------------------------


def documented_endpoints() -> set[tuple[str, str]]:
    text = CONTRACT.read_text(encoding="utf-8")
    return {
        (match.group("method"), normalize_path(match.group("path")))
        for match in ENDPOINT.finditer(text)
    }


def actual_endpoints() -> set[tuple[str, str]]:
    sys.path.insert(0, str(BACKEND))
    app = _load_main().app

    routes: set[tuple[str, str]] = set()
    for route in app.routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", None) or set()
        for method in methods:
            if method not in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                continue
            routes.add((method, normalize_path(path)))
            if path.startswith("/api/v1"):
                routes.add((method, normalize_path(path[len("/api/v1") :])))
    return routes


def check_endpoints() -> list[str]:
    problems: list[str] = []
    actual = actual_endpoints()
    for method, path in sorted(documented_endpoints()):
        if (method, path) not in actual:
            problems.append(f"api-contract.md: 写了但没有实现 → {method} {path}")
    return problems


# ---------------------------------------------------------------------------
# 3. 事件类型
# ---------------------------------------------------------------------------


def documented_events() -> set[str]:
    text = CONTRACT.read_text(encoding="utf-8")
    events: set[str] = set()
    for match in EVENT_LIST.finditer(text):
        events.update(BACKTICK_NAME.findall(match.group(1)))
    return events


def actual_events() -> set[str]:
    events: set[str] = set()
    for path in (BACKEND / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for match in EVENT_EMIT.finditer(text):
            events.add(match.group(1) or match.group(2))
        events.update(EVENT_TYPE_FIELD.findall(text))
    return events


def check_events() -> list[str]:
    problems: list[str] = []
    actual = actual_events()
    for event in sorted(documented_events()):
        if event not in actual:
            problems.append(f"api-contract.md: 写了但没人发的事件 → {event}")
    return problems


# ---------------------------------------------------------------------------
# 4. 功能文档索引
# ---------------------------------------------------------------------------


def check_index() -> list[str]:
    problems: list[str] = []
    index_text = FEATURES_INDEX.read_text(encoding="utf-8")
    listed = {
        target for target in MARKDOWN_LINK.findall(index_text) if target.endswith(".md")
    }
    for name in sorted(listed):
        if not (FEATURES_INDEX.parent / name).exists():
            problems.append(f"features/README.md: 索引指向不存在的文档 {name}")

    on_disk = {
        path.relative_to(FEATURES_INDEX.parent).as_posix()
        for path in FEATURES_INDEX.parent.rglob("*.md")
        if path != FEATURES_INDEX
    }
    for name in sorted(on_disk):
        if name not in listed:
            problems.append(f"features/README.md: 文档没有进索引 → {name}")
    return problems


# ---------------------------------------------------------------------------
# 5. 代码引用
# ---------------------------------------------------------------------------


def check_code_refs() -> list[str]:
    problems: list[str] = []
    for doc in iter_docs():
        text = doc.read_text(encoding="utf-8")
        for ref in CODE_REF.findall(text):
            candidate = ref.replace("\\", "/")
            if not candidate.startswith(CODE_REF_PREFIXES):
                continue
            if any((base / candidate).exists() for base in CODE_BASES):
                continue
            problems.append(f"{doc.relative_to(ROOT)}: 引用的代码位置不存在 → {ref}")
    return problems


CHECKS = (
    ("坏链接", check_links),
    ("契约端点", check_endpoints),
    ("事件类型", check_events),
    ("功能文档索引", check_index),
    ("代码引用", check_code_refs),
)


def run() -> list[tuple[str, list[str]]]:
    results: list[tuple[str, list[str]]] = []
    for name, check in CHECKS:
        results.append((name, check()))
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="校验文档与实现是否一致")
    parser.add_argument("--quiet", action="store_true", help="只在有问题时输出")
    args = parser.parse_args()

    results = run()
    total = sum(len(items) for _, items in results)
    if total == 0:
        if not args.quiet:
            print("文档与实现一致：5 项检查全部通过")
        return 0

    for name, items in results:
        if not items:
            continue
        print(f"\n[{name}] {len(items)} 个问题")
        for item in items:
            print(f"  - {item}")
    print(f"\n共 {total} 个问题")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
