"""统计 inventory 的状态条数，并生成 §0 / §0.1 的规模与构成表。

三块内容都由本脚本负责，避免「文档里写着 78 个文件、实际 170 个」这种漂移：

1. §0「规模对照」的表格与结论段——数字全部实测，`--write` 重新生成；
2. §0.1「差距的构成」的三行分组——同样实测生成，防止换基线后正文还在说旧结论；
3. §15 的三行合计——与各节逐行打勾的结果比对（`--strict`）。

用法：
    python scripts/count_inventory.py            # 打印汇总，并提示指标块是否过期
    python scripts/count_inventory.py --write    # 重新生成 §0 / §0.1 指标块
    python scripts/count_inventory.py --strict   # 指标块或 §15 数字不符时退出码 1（可进 CI）
    python scripts/count_inventory.py --refresh-octop --write
                                             # 换对标基线版本（需要本地有 Octop/ 副本）

口径（写在脚本里，改口径就改这里）：
    - 后端文件 / 行数只统计 `backend/app/**.py`，不含 `tests/` 与 `.venv`；
    - 前端统计 `frontend/src` 下的 *.ts / *.tsx；
    - 用例数只数 `def test_*`，参数化展开前；收集后的条数略多，属正常；
    - Octop 侧的数字**钉在 `scripts/octop-baseline.json`**：副本目录 `Octop/`
      是 gitignore 的，CI 的检出里没有，现场实测会让本地与 CI 算出两套数，
      文档就不可能同时在两边成立。版本号也钉在同一个文件里，
      避免「实测了新版、文档还标着旧版」的静默错配；
    - 换基线版本跑 `python scripts/count_inventory.py --refresh-octop --write`
      （需要本地有 `Octop/` 副本），脚本重钉数字与版本号并重写文档；
    - Octop 的 `tests/` 在 `src/octop` 之外，单独统计并单独成行，不混进「后端代码行」。
"""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "features" / "planning" / "octop-feature-inventory.md"

STATUS = (("\u2705", "ok"), ("\U0001f7e1", "partial"), ("\u274c", "missing"))
SKIP_SECTIONS = ("0.", "15.", "16.", "17.", "18.")

METRICS_START = "<!-- inventory-metrics:start -->"
METRICS_END = "<!-- inventory-metrics:end -->"
COMPOSITION_START = "<!-- inventory-composition:start -->"
COMPOSITION_END = "<!-- inventory-composition:end -->"

# 对标基线：钉在 `scripts/octop-baseline.json` 里。
#
# 为什么不用现场实测：现场实测需要仓内的 `Octop/` 副本，而那个目录是
# gitignore 的（副本不进仓库），CI 的检出里没有。于是同一条命令在本地
# 读到的是副本当前版本、在 CI 读到的是兜底常量——两边算出的 §0 不一样，
# 文档就不可能同时在本地和 CI 里成立，这道门只会恒红。
#
# 钉住之后：门禁比对的是「文档里的表 == 基线文件里的数」，同源可比。
# 换基线版本时显式跑 `--refresh-octop`（需要本地有 Octop/ 副本），
# 由脚本重钉并写回 JSON，同时把版本号写进 `ref`，避免「实测了 b12
# 却还标着 b9」这种静默错配。
BASELINE_PATH = Path(__file__).resolve().parent / "octop-baseline.json"


def _load_baseline() -> tuple[str, dict[str, int], dict[str, int]]:
    """读基线文件。返回 (版本标签, 规模指标, §0.1 分组行数)。"""
    if not BASELINE_PATH.is_file():
        raise FileNotFoundError(f"对标基线文件丢了：{BASELINE_PATH}")
    payload = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    return (
        str(payload["ref"]),
        dict(payload["metrics"]),
        dict(payload["composition"]),
    )


OCTOP_REF, OCTOP_BASELINE, OCTOP_COMPOSITION_BASELINE = _load_baseline()

OCTOP_DIR = ROOT / "Octop"
OCTOP_SRC = OCTOP_DIR / "src" / "octop"
OCTOP_TESTS_DIR = OCTOP_DIR / "tests"
OCTOP_PLUGINS_DIR = OCTOP_DIR / "plugins"
OCTOP_FRONTEND = "dashboard（React）+ desktop + mobile"

# §0.1 的分组。目录列表是本文件里唯一的主观判断：什么算「接入与端」、
# 什么算「内容与运营」。行数本身不在这里——钉在基线文件里。
OCTOP_GROUPS: tuple[tuple[str, tuple[str, ...], str], ...] = (
    (
        "接入与端",
        (
            "src/octop/infra/gateway",
            "src/octop/infra/bridge",
            "src/octop/infra/connectors",
            "src/octop/infra/voice",
            "src/octop/infra/proactive",
            "src/octop/cli",
            "src/octop/infra/setup",
            "plugins",
            "desktop",
        ),
        "IM 渠道 / 实例互联 / 连接器 / 语音 / 主动关怀 / CLI / 部署 / 插件与桌面端",
    ),
    (
        "内容与运营",
        ("src/octop/infra/agents/experts", "src/octop/infra/market", "src/octop/i18n"),
        "专家与市场元数据、多语言文案——随产品运营增删，不是平台能力",
    ),
    (
        "内核（其余）",
        (),
        "Agent 运行时、工具治理、知识库、记忆、认证、备份、API 面",
    ),
)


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


def measure_octop() -> dict[str, int]:
    """对标侧的规模指标——取基线里钉住的值。

    不做现场实测：现场实测需要仓内的 `Octop/` 副本（gitignore，CI 没有），
    本地与 CI 会算出两套数，文档就没法同时在两边成立。详见 BASELINE_PATH
    处的说明。换基线用 `--refresh-octop`。
    """
    return dict(OCTOP_BASELINE)


def measure_octop_live() -> dict[str, int]:
    """现场实测对标侧（只给 `--refresh-octop` 用）。"""
    if not OCTOP_SRC.is_dir():
        return dict(OCTOP_BASELINE)

    src = _py_files(OCTOP_SRC)
    api_py = _py_files(OCTOP_SRC / "api")
    api_text = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in api_py)
    tests = sorted(OCTOP_TESTS_DIR.rglob("test_*.py")) if OCTOP_TESTS_DIR.is_dir() else []
    return {
        "src_files": len(src),
        "src_lines": _line_count(src),
        "router_files": len(_py_files(OCTOP_SRC / "api" / "routers")),
        "endpoints": len(re.findall(r"@\w+\.(?:get|post|put|patch|delete)\(", api_text)),
        "test_files": len(tests),
        "test_lines": _line_count(tests),
        "test_funcs": sum(
            len(re.findall(r"^\s*(?:async\s+)?def test_", p.read_text(encoding="utf-8", errors="replace"),
                           re.MULTILINE))
            for p in tests
        ),
        "plugin_dirs": len([d for d in OCTOP_PLUGINS_DIR.iterdir() if d.is_dir()])
        if OCTOP_PLUGINS_DIR.is_dir() else OCTOP_BASELINE["plugin_dirs"],
    }


def render_metrics(m: dict[str, object], o: dict[str, int]) -> str:
    code_lines = int(m["app_lines"])  # type: ignore[arg-type]
    our_endpoints = int(m["endpoints"])  # type: ignore[arg-type]
    our_tests = int(m["test_funcs"])  # type: ignore[arg-type]
    # 只算「我们落后多少倍」；对方更小的维度不写成 0.x 倍，免得读成「它更强」。
    line_ratio = o["src_lines"] / code_lines if code_lines else 0.0
    tools = m["tools"]
    assert isinstance(tools, list)
    skill_n = sum(1 for name in tools if name.startswith("skill."))
    git_n = sum(1 for name in tools if name.startswith("git."))
    plain = [name for name in tools if not name.startswith(("skill.", "git."))]
    tool_text = f"{len(tools)} 个（" + " / ".join(plain) + f" / skill.* {skill_n} 个 / git.* {git_n} 个）"

    def pct(ours: int, theirs: int) -> str:
        return f"{ours / theirs * 100:.0f}%" if theirs else "—"

    rows = [
        f"| 维度 | Octop（{OCTOP_REF}） | 本项目 |",
        "|---|---|---|",
        f"| 后端 Python 文件 | {o['src_files']} | {m['app_files']} |",
        f"| 后端代码行 | {o['src_lines']:,} | {code_lines:,} |",
        f"| API 端点 | {o['endpoints']}（{o['router_files']} 个路由文件） | {our_endpoints}"
        f"（{m['api_files']} 个文件、{m['routers']} 个 router） |",
        f"| 前端 | {OCTOP_FRONTEND} | {m['fe_files']} 个 ts/tsx、{int(m['fe_lines']):,} 行、"
        f"{m['views']} 个视图 |",
        f"| 内建工具 | 主仓 {o['plugin_dirs']} 个插件目录（26 个内置插件已移出主仓） | {tool_text} |",
        f"| 测试 | {o['test_files']} 个测试文件、{o['test_funcs']:,} 个用例函数、"
        f"{o['test_lines']:,} 行（`Octop/tests/`，不计入上面的后端行数） | "
        f"{m['test_files']} 个测试文件、{our_tests:,} 个用例函数（参数化展开前）"
        f"+ {m['rust_tests']} 条 Rust 单测 |",
        "",
        f"**结论先行**：后端代码是对方的 {pct(code_lines, o['src_lines'])}"
        f"（{o['src_lines']:,} vs {code_lines:,} 行，差 {line_ratio:.1f} 倍），"
        f"API 端点 {pct(our_endpoints, o['endpoints'])}"
        f"（{o['endpoints']} vs {our_endpoints}），"
        f"用例数 {pct(our_tests, o['test_funcs'])}"
        f"（{o['test_funcs']:,} vs {our_tests:,}）。",
        "差距**不在产品内容**（旧口径「44% 是内容与生态」已随 v1.0.3b9 失效，见 §0.1），"
        "而在 Agent 运行时的广度、API 面与测试厚度——这三样只能逐条补，不能靠搬运。",
    ]
    return "\n".join(rows)


def measure_composition(o: dict[str, int]) -> list[tuple[str, int, str]] | None:
    """§0.1 的三行分组——取基线里钉住的行数。

    和 `measure_octop` 同一个理由：门禁要比对的是「文档里的表 == 基线里的数」，
    两边同源才可比。现场实测走 `measure_composition_live()`，只在
    `--refresh-octop` 时用。
    """
    pinned = OCTOP_COMPOSITION_BASELINE
    missing = [name for name, _paths, _note in OCTOP_GROUPS if name not in pinned]
    if missing:
        raise SystemExit(f"基线文件缺少分组行数：{'、'.join(missing)}")
    return [(name, pinned[name], note) for name, _paths, note in OCTOP_GROUPS]


def measure_composition_live(o: dict[str, int]) -> list[tuple[str, int, str]] | None:
    """现场实测 §0.1 的三行分组（只给 `--refresh-octop` 用）。"""
    if not OCTOP_SRC.is_dir():
        return None

    in_src_total = 0
    per_group: dict[str, int] = {}
    for name, paths, _note in OCTOP_GROUPS:
        total = 0
        for rel in paths:
            path = OCTOP_DIR / rel
            if not path.is_dir():
                continue
            lines = _line_count(_py_files(path))
            if rel.startswith("src/octop/"):
                in_src_total += lines
            total += lines
        per_group[name] = total

    kernel = o["src_lines"] - in_src_total
    rows = [(name, per_group[name], note) for name, _paths, note in OCTOP_GROUPS[:-1]]
    rows.append((OCTOP_GROUPS[-1][0], kernel, OCTOP_GROUPS[-1][2]))
    return rows


def render_composition(rows: list[tuple[str, int, str]] | None) -> str:
    if rows is None:
        return "（仓内没有 `Octop/` 副本，本节无法实测——把对标副本放回 `Octop/` 后跑 `--write`。）"
    total = sum(lines for _name, lines, _note in rows)
    out = [
        "| 分组 | Python 行 | 占比 | 包含 |",
        "|---|---|---|---|",
    ]
    for name, lines, note in rows:
        share = lines / total * 100 if total else 0.0
        out.append(f"| {name} | {lines:,} | {share:.1f}% | {note} |")
    out.append(f"| **合计** | **{total:,}** | 100% | `src/octop` + 仓根 `plugins/`、`desktop/` 的 Python |")
    return "\n".join(out)


def _block(text: str, start_mark: str, end_mark: str) -> str:
    start = text.find(start_mark)
    end = text.find(end_mark)
    if start < 0 or end < 0 or end < start:
        return ""
    return text[start + len(start_mark):end].strip()


def _has_block(text: str, start_mark: str, end_mark: str) -> bool:
    """两个标记都在才算「这篇文档有这个块」；只在一半，是文档坏了。"""
    has_start = start_mark in text
    has_end = end_mark in text
    if has_start != has_end:
        raise SystemExit(f"指标块标记只写了一半：{start_mark} / {end_mark}")
    return has_start


def current_metrics_block() -> str:
    return _block(DOC.read_text(encoding="utf-8"), METRICS_START, METRICS_END)


def current_composition_block() -> str:
    return _block(DOC.read_text(encoding="utf-8"), COMPOSITION_START, COMPOSITION_END)


def _octop_ref() -> str:
    """副本的版本标签与短 commit。取不到就只留标签。"""
    tag = ""
    sha = ""
    try:
        tag = subprocess.run(
            ["git", "-C", str(OCTOP_DIR), "describe", "--tags"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        ).stdout.strip()
        sha = subprocess.run(
            ["git", "-C", str(OCTOP_DIR), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return " / ".join(part for part in (tag, sha) if part) or "未知版本"


def refresh_octop_baseline() -> None:
    """从仓内 `Octop/` 副本重钉基线，写回 `scripts/octop-baseline.json`。

    换基线版本时显式跑一次。它同时改数字和版本号，所以不会出现
    「实测了 b12、文档还标着 b9」这种静默错配——以前那是因为
    §0 现场实测、版本号手写，两边各说各话。
    """
    if not OCTOP_SRC.is_dir():
        raise SystemExit("仓内没有 Octop/ 副本，无法重钉基线")
    live = measure_octop_live()
    composition = measure_composition_live(live)
    if composition is None:
        raise SystemExit("仓内没有 Octop/ 副本，无法重钉 §0.1 的分组行数")
    payload = {
        "ref": _octop_ref(),
        "metrics": live,
        "composition": {name: lines for name, lines, _note in composition},
    }
    BASELINE_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"基线已重钉：{BASELINE_PATH.name}（{payload['ref']}）")


def _reload_baseline() -> None:
    """把重钉后的基线读回内存——否则这次运行还在用旧数。"""
    global OCTOP_REF, OCTOP_BASELINE, OCTOP_COMPOSITION_BASELINE
    OCTOP_REF, OCTOP_BASELINE, OCTOP_COMPOSITION_BASELINE = _load_baseline()


def write_metric_blocks() -> None:
    text = DOC.read_text(encoding="utf-8")
    octop = measure_octop()
    blocks = [(METRICS_START, METRICS_END, render_metrics(measure(), octop))]
    # §0.1 不是每篇文档都有（测试里的最小文档就没有），有标记才写。
    if _has_block(text, COMPOSITION_START, COMPOSITION_END):
        rows = measure_composition(octop)
        # 没有对标副本就实测不了成分表。这时保留文档里已有的表格，
        # 别拿占位文案把它覆盖掉——CI 里没有 Octop/ 副本，
        # 覆盖一次就再也测不出真实成分了。
        if rows is not None:
            blocks.append((COMPOSITION_START, COMPOSITION_END, render_composition(rows)))
    for start_mark, end_mark, block in blocks:
        start = text.find(start_mark)
        end = text.find(end_mark)
        if start < 0 or end < 0 or end < start:
            raise SystemExit(f"文档里找不到指标块的标记：{start_mark} / {end_mark}")
        text = text[: start + len(start_mark)] + "\n" + block + "\n" + text[end:]
    DOC.write_text(text, encoding="utf-8")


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

    if "--refresh-octop" in argv:
        refresh_octop_baseline()
        # 重钉完要把新基线读回内存，否则这次运行还在用旧数写文档。
        _reload_baseline()

    if "--write" in argv:
        write_metric_blocks()
        print("§0 / §0.1 指标块已按实测重写")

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
    octop = measure_octop()
    doc_text = DOC.read_text(encoding="utf-8")
    blocks = [("§0", render_metrics(metrics, octop).strip(), current_metrics_block())]
    if _has_block(doc_text, COMPOSITION_START, COMPOSITION_END):
        rows = measure_composition(octop)
        if rows is None:
            # 仓内没有对标副本时，这份表实测不出来。拿占位文案去和已提交的
            # 表格比对必然不一致——CI 上没有 Octop/ 副本，这道门就会恒红。
            # 实测不了就跳过比对，不给 CI 制造假失败。
            print("§0.1 无对标副本，无法实测，跳过比对")
        else:
            blocks.append(("§0.1", render_composition(rows).strip(), current_composition_block()))
    for label, expected, actual in blocks:
        if actual != expected:
            print(f"{label} 指标块与实测不一致（跑 --write 重新生成）")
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
