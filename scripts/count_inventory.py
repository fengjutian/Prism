"""统计 inventory 的状态条数，并生成 §0 的规模对照表。

两块内容都由本脚本负责，避免「文档里写着 78 个文件、实际 170 个」这种漂移：

1. §0「规模对照」的表格与结论段——数字全部实测，`--write` 重新生成；
2. §15 的三行合计——与各节逐行打勾的结果比对（`--strict`）。

用法：
    python scripts/count_inventory.py            # 打印汇总，并提示 §0 是否过期
    python scripts/count_inventory.py --write    # 重新生成 §0 指标块
    python scripts/count_inventory.py --strict   # §0 块或 §15 数字不符时退出码 1（可进 CI）

口径（写在脚本里，改口径就改这里）：
    - 后端文件 / 行数只统计 `backend/app/**.py`，不含 `tests/` 与 `.venv`；
    - 前端统计 `frontend/src` 下的 *.ts / *.tsx；
    - 用例数只数 `def test_*`，参数化展开前；收集后的条数略多，属正常；
    - Octop 侧的数字是外部实测常量，不随本仓库变化。
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "features" / "planning" / "octop-feature-inventory.md"

STATUS = (("\u2705", "ok"), ("\U0001f7e1", "partial"), ("\u274c", "missing"))
SKIP_SECTIONS = ("0.", "15.", "16.", "17.", "18.")

METRICS_START = "<!-- inventory-metrics:start -->"
METRICS_END = "<!-- inventory-metrics:end -->"

# Octop 侧的实测常量（src/octop，657 个 py 文件），不随本仓库变化。
OCTOP_PY_FILES = 657
OCTOP_LINES = 125_000
OCTOP_ROUTES = 55
OCTOP_FRONTEND = "dashboard（React，含插件渲染宿主）+ desktop + mobile"
OCTOP_BUILTINS = "26 个插件（air-quality、bilibili-anime、weather、tetris…）"
OCTOP_TESTS = "未见统计"


def collect() -> tuple[dict[str, dict[str, int]], dict[str, int]]:
    lines = DOC.read_text(encoding="utf-8").splitlines()
    section = "?"
    per_section: dict[str, dict[str, int]] = {}

    for line in lines:
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        if not line.startswith("| ") or line.startswith("| 能力") or line.startswith("|---"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if len(cells) < 3:
            continue
        for mark, key in STATUS:
            if cells[-1].startswith(mark):
                bucket = per_section.setdefault(section, {"ok": 0, "partial": 0, "missing": 0})
                bucket[key] += 1
                break

    total = {"ok": 0, "partial": 0, "missing": 0}
    for name, counts in per_section.items():
        if name.startswith(SKIP_SECTIONS):
            continue
        for key in total:
            total[key] += counts[key]
    return per_section, total


def declared_totals() -> dict[str, int | None]:
    """从 §15 的表格里读出「已有 / 部分 / 没有」三个数字。

    **缺失用 None 表示，不直接丢掉整个结果。** 早期实现用
    `if len(numbers) == 3 else None`——§15 少写一行 🟡 时整个比对被跳过，
    而 `--strict` 照样返回 0：CI 看起来在守着这张表，其实没守。
    现在缺哪行就报哪行，由调用方决定是否判失败。
    """
    text = DOC.read_text(encoding="utf-8")
    numbers: dict[str, int | None] = {}
    for mark, key in (("\u2705", "ok"), ("\U0001f7e1", "partial"), ("\u274c", "missing")):
        match = re.search(rf"^\| {mark}[^|]*\| (\d+) \|", text, re.MULTILINE)
        numbers[key] = int(match.group(1)) if match else None
    return numbers


# ---------------------------------------------------------------------------
# §0 规模指标：全部实测，不手填
# ---------------------------------------------------------------------------


def _py_files(base: Path) -> list[Path]:
    if not base.is_dir():
        return []
    return sorted(p for p in base.rglob("*.py") if "__pycache__" not in p.parts)


def _line_count(paths: list[Path]) -> int:
    return sum(len(p.read_text(encoding="utf-8", errors="replace").splitlines()) for p in paths)


def _resolve_tool_names(root: Path) -> list[str]:
    """扫 app/services 下的内建工具名。

    工具名分散在几种写法里：`X_TOOL_NAME = "a.b"`、`X_TOOL_NAMES = (A, B)`（元组里
    引用的是同模块字符串常量），以及 `BUILTIN_IMPLEMENTATIONS` 的字典键。用 AST 解析
    而不是 import：import app.* 会连数据库一起初始化，文档脚本不该有这种副作用。
    """
    names: set[str] = set()
    for path in _py_files(root / "backend/app/services"):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:  # 语法错误的文件交给测试/ruff，这里跳过
            continue
        consts: dict[str, str] = {}
        for node in tree.body:
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if len(targets) != 1:
                    continue
                target = targets[0]
                if isinstance(target, ast.Name) and isinstance(node.value, ast.Constant) \
                        and isinstance(node.value.value, str):
                    consts[target.id] = node.value.value
        for node in tree.body:
            if not isinstance(node, (ast.Assign, ast.AnnAssign)):
                continue
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if len(targets) != 1 or not isinstance(targets[0], ast.Name):
                continue
            target = targets[0]
            if target.id.endswith("_TOOL_NAME") and isinstance(node.value, ast.Constant) \
                    and isinstance(node.value.value, str):
                names.add(node.value.value)
            elif target.id.endswith("_TOOL_NAMES") and isinstance(node.value, (ast.Tuple, ast.List)):
                for elt in node.value.elts:
                    if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                        names.add(elt.value)
                    elif isinstance(elt, ast.Name) and elt.id in consts:
                        names.add(consts[elt.id])
            elif target.id == "BUILTIN_IMPLEMENTATIONS" and isinstance(node.value, ast.Dict):
                for key in node.value.keys:
                    if isinstance(key, ast.Constant) and isinstance(key.value, str):
                        names.add(key.value)
    return sorted(names)


def measure() -> dict[str, object]:
    app_files = _py_files(ROOT / "backend/app")
    test_files = sorted((ROOT / "backend/tests").rglob("test_*.py"))
    test_funcs = 0
    for path in test_files:
        test_funcs += len(re.findall(
            r"^\s*(?:async\s+)?def test_", path.read_text(encoding="utf-8", errors="replace"),
            re.MULTILINE,
        ))

    api_dir = ROOT / "backend/app/api"
    # 递归统计：端点层拆进了 `api/v1/<域>/` 子包，非递归的 glob 会在重构后
    # 悄悄数成 0 个文件、0 个端点，而 `--strict` 照样通过——正是要防的那种漂移。
    api_files = _py_files(api_dir)
    api_text = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in api_files)
    endpoints = len(re.findall(r"@\w+\.(?:get|post|put|patch|delete)\(", api_text))
    # 挂到应用上的 router 数：注册点唯一，在 `app/api/router.py`。
    registry_py = api_dir / "router.py"
    routers = len(re.findall(r"\.include_router\(", registry_py.read_text(encoding="utf-8"))) \
        if registry_py.is_file() else 0

    fe_files = [
        p for p in (ROOT / "frontend/src").rglob("*")
        if p.suffix in {".ts", ".tsx"} and p.is_file()
    ]
    nav_py = ROOT / "frontend/src/routes/navigation.tsx"
    views = len(re.findall(r"\{id: \"", nav_py.read_text(encoding="utf-8"))) if nav_py.is_file() else 0

    rust_files = [
        p for p in (ROOT / "rust-executor").rglob("*.rs")
        if "target" not in p.parts and p.is_file()
    ]
    rust_tests = 0
    for path in rust_files:
        rust_tests += len(re.findall(
            r"#\[(?:tokio::)?test\]", path.read_text(encoding="utf-8", errors="replace")
        ))

    return {
        "app_files": len(app_files),
        "app_lines": _line_count(app_files),
        "api_files": len(api_files),
        "routers": routers,
        "endpoints": endpoints,
        "fe_files": len(fe_files),
        "fe_lines": _line_count(fe_files),
        "views": views,
        "tools": _resolve_tool_names(ROOT),
        "test_files": len(test_files),
        "test_funcs": test_funcs,
        "rust_tests": rust_tests,
    }


def render_metrics(m: dict[str, object]) -> str:
    code_lines = int(m["app_lines"])  # type: ignore[arg-type]
    ratio = OCTOP_LINES / code_lines if code_lines else 0.0
    tools = m["tools"]
    assert isinstance(tools, list)
    skill_n = sum(1 for name in tools if name.startswith("skill."))
    git_n = sum(1 for name in tools if name.startswith("git."))
    plain = [name for name in tools if not name.startswith(("skill.", "git."))]
    tool_text = f"{len(tools)} 个（" + " / ".join(plain) + f" / skill.* {skill_n} 个 / git.* {git_n} 个）"

    rows = [
        "| 维度 | Octop | 本项目 |",
        "|---|---|---|",
        f"| 后端 Python 文件 | {OCTOP_PY_FILES} | {m['app_files']} |",
        f"| 后端代码行 | ~{OCTOP_LINES:,} | {code_lines:,} |",
        f"| API 路由模块 | {OCTOP_ROUTES} | {m['api_files']} 个文件、{m['routers']} 个 router、"
        f"{m['endpoints']} 个端点 |",
        f"| 前端 | {OCTOP_FRONTEND} | {m['fe_files']} 个 ts/tsx、{int(m['fe_lines']):,} 行、"
        f"{m['views']} 个视图 |",
        f"| 内建工具 | {OCTOP_BUILTINS} | {tool_text} |",
        f"| 测试 | {OCTOP_TESTS} | {m['test_files']} 个测试文件、{m['test_funcs']} 个用例函数"
        f"（参数化展开前）+ {m['rust_tests']} 条 Rust 单测 |",
        "",
        f"**结论先行**：代码量仍差约 {ratio:.1f} 倍（≈{OCTOP_LINES:,} 行 vs {code_lines:,} 行），"
        "但**第一层（不依赖外部基础设施）的差距已基本填平**；",
        "剩下的差距集中在插件生态、团队协作、多渠道、多模态与各种端。",
    ]
    return "\n".join(rows)


def current_metrics_block() -> str:
    text = DOC.read_text(encoding="utf-8")
    start = text.find(METRICS_START)
    end = text.find(METRICS_END)
    if start < 0 or end < 0 or end < start:
        return ""
    return text[start + len(METRICS_START):end].strip()


def write_metrics_block() -> None:
    text = DOC.read_text(encoding="utf-8")
    start = text.find(METRICS_START)
    end = text.find(METRICS_END)
    if start < 0 or end < 0 or end < start:
        raise SystemExit(f"文档里找不到 §0 的标记：{METRICS_START} / {METRICS_END}")
    block = render_metrics(measure())
    updated = text[: start + len(METRICS_START)] + "\n" + block + "\n" + text[end:]
    DOC.write_text(updated, encoding="utf-8")


def main(argv: list[str]) -> int:
    # 本脚本要打印 ✅/🟡/❌ 与中文段名。Windows 控制台默认 GBK，直接 print
    # 会抛 UnicodeEncodeError——退出码 1 与「数字不一致」撞在一起，调用方
    # 分不清是哪个原因。按 scripts/dev.py 的同一套办法把流统一成 UTF-8，
    # 且对不可编码字符降级，绝不让统计脚本因为编码崩掉。
    for stream in (sys.stdout, sys.stderr):
        try:
            if not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors="replace")
            else:
                stream.reconfigure(errors="replace")
        except Exception:
            pass

    if "--write" in argv:
        write_metrics_block()
        print("§0 指标块已按实测重写")

    per_section, total = collect()
    for name, counts in per_section.items():
        if name.startswith(SKIP_SECTIONS):
            continue
        print(f"{name:<20} ok={counts['ok']:>3}  partial={counts['partial']:>3}  missing={counts['missing']:>3}")

    print("-" * 52)
    print(f"合计: ok={total['ok']}  partial={total['partial']}  missing={total['missing']}  "
          f"共 {sum(total.values())} 条")

    failed = False

    metrics = measure()
    expected = render_metrics(metrics).strip()
    actual = current_metrics_block()
    if actual != expected:
        print("§0 指标块与实测不一致（跑 --write 重新生成）")
        if "--strict" in argv:
            failed = True

    declared = declared_totals()
    absent = sorted(key for key, value in declared.items() if value is None)
    if absent:
        # §15 的三行必须齐全。少一行不是「没声明」，是「这张表坏了」——
        # 直接判失败，别让它安静地跳过比对。
        print(f"§15 声明缺失：{', '.join(absent)}（✅ / 🟡 / ❌ 三行必须都有）")
        if "--strict" in argv:
            failed = True
    else:
        print("§15 声明: " + "  ".join(f"{key}={value}" for key, value in declared.items() if value is not None))
        mismatch = {key: (declared[key], total[key]) for key in total if declared[key] != total[key]}
        if mismatch:
            print(f"不一致（声明 vs 实际）: {mismatch}")
            if "--strict" in argv:
                failed = True
        else:
            print("一致 ✅")

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
