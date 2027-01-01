#!/usr/bin/env python3
"""一条命令跑完本地所有门禁。

**为什么需要它**：这个仓库的门禁设计得挺好（mypy 棘轮、覆盖率门槛、前后端
类型契约、文档契约、UI 视觉回归），但门禁只在 CI 里跑，提交之前没人跑。
结果是「CI 红了 → 没人看 → 继续提交 → 下一个门禁也红」，失败集合只会变大。

实测过的教训：main 连续 17 天全红（243 次运行全败），期间 12 道质量关卡
一次都没执行过——因为最先跑的 `ruff format --check` 就挂了，后面全部 skipped。

用法::

    python scripts/check_all.py            # 全部门禁
    python scripts/check_all.py --fast     # 跳过 pytest / vitest / cargo test
    python scripts/check_all.py --fix      # 先自动修（ruff format、biome format）再检查

覆盖 CI 的全部 job：backend（含 gateway 子包）、frontend、sdk、rust-executor、memory、harness，
外加文档清单 / 文档契约 / 前后端类型契约三道仓库级门禁。MySQL 那条需要真实 MySQL 8 实例，
本地跑不了，只有 CI 的 mysql job 会验。稳定性专项（崩溃一致性 + 业务并发）也单独跑一遍，
与 CI 的 stability job 对齐。

退出码 0 = 全过，1 = 有门禁没过。**和 CI 跑的是同一批检查**，所以本地过了
基本等价于 CI 会绿（MySQL 那条除外）。
"""

from __future__ import annotations

import argparse
import atexit
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUALITY_GATES_SRC = ROOT / "packages" / "quality-gates" / "src"
if str(QUALITY_GATES_SRC) not in sys.path:
    sys.path.insert(0, str(QUALITY_GATES_SRC))

from oaos_quality_gates import Gate, GateResult, GateRunner, write_json_report  # noqa: E402

BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
RUST_EXECUTOR = ROOT / "rust-executor"
SDK = ROOT / "sdk" / "python"
GATEWAY = ROOT / "packages" / "gateway"
HARNESS = ROOT / "packages" / "harness"
MEMORY = ROOT / "packages" / "memory"
WORKFLOW_DSL = ROOT / "packages" / "workflow-dsl"
IS_WINDOWS = os.name == "nt"


def _venv_python() -> str:
    """优先用 backend/.venv 里的解释器——CI 装的就是它，版本一致门禁才准。"""
    for candidate in (
        BACKEND / ".venv" / "Scripts" / "python.exe",
        BACKEND / ".venv" / "bin" / "python",
    ):
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _npm() -> list[str]:
    """Windows 上 npm 是 npm.cmd，subprocess 得按 .cmd 调才不会报 WinError 193。"""
    if IS_WINDOWS:
        return ["cmd", "/c", "npm"]
    return ["npm"]


def _npx() -> list[str]:
    if IS_WINDOWS:
        return ["cmd", "/c", "npx"]
    return ["npx"]


def _temp_env() -> dict[str, str]:
    """把临时目录钉到工作区内。

    两个理由，都是实测出来的：

    1. **SQLite 需要临时文件**：删 FTS5 虚拟表、大事务落盘时，SQLite 会往
       OS 临时目录写 scratch 文件。受限的桌面沙箱里系统 ``%TEMP%`` 不可写，
       于是直接报 ``unable to open database file``——库文件明明在仓库里，
       只是临时文件没地方放（``memory`` 包一度因此多出 6 条假失败）。
    2. **别把临时文件落在仓库里**：系统临时目录不可写时，Python 3.12 的
       ``tempfile.gettempdir()`` 会回落到 cwd，pytest 的 ``tmp_path`` 于是
       生成在仓库内（``packages/memory/pytest-of-*/``），会被仓库的自动提交机制扫进版本库。

    这里**无条件**改写而不是「探测到不可写才改」：同一台机器上，
    ``uv`` 托管的 Python 能写系统 TEMP，venv 里的 Python 不能——同一个解释器
    只因为进程环境不同就判定相反，探针式判断不可靠。
    CI 的 Linux 上 ``/tmp`` 可写，这段是等价替换而不是行为变更。
    """
    fallback = BACKEND / ".runtime" / "temp"
    fallback.mkdir(parents=True, exist_ok=True)
    return {"TMPDIR": str(fallback), "TEMP": str(fallback), "TMP": str(fallback)}


def _ci_env() -> dict[str, str]:
    """把环境对齐到 CI。

    本机 `backend/.env` 里往往开了真实模型、开了运行时设置开关——CI 的检出
    里没有 .env，这些默认都是关的。不对齐的话，本地会看到一堆 CI 看不到的
    失败（比如评测套件真去调了本机配的模型），久而久之就没人信本地结果了。
    """
    env = {
        "MODEL_PROVIDER": "mock",
        "RUNTIME_SETTINGS_ENABLED": "false",
    }
    env.update(_temp_env())
    return env


def _eval_env() -> dict[str, str]:
    """评测套件单独再覆盖两项。

    - 库：CI 每次都是空库；本机是日常开发库，里面已经有 echo 工具了，
      再注册一次会 409，整个 tools 套件假失败。
    - 模型目录：CI 没有本地模型目录，Agent 的模型解析不到具体上游，
      才会走评测注入的确定性 provider；本机配了目录就会走真实模型。
    """
    env = _ci_env()
    tests = BACKEND / ".runtime" / "tests"
    tests.mkdir(parents=True, exist_ok=True)
    run = tempfile.TemporaryDirectory(prefix="eval-", dir=tests, ignore_cleanup_errors=True)
    atexit.register(run.cleanup)
    directory = Path(run.name)
    env["DATABASE_URL"] = f"sqlite:///{(directory / 'evaluation.db').as_posix()}"
    env["LOCAL_MODEL_CATALOG_PATH"] = str(directory / "catalog.sqlite3")
    return env


def _memory_pytest_argv() -> list[str]:
    """记忆包的 pytest 命令。

    Windows 上有 4 条上游测试是平台假设（POSIX 路径、``USERPROFILE``、
    路径分隔符、symlink 权限），在 Linux CI 上会过。本地跑必须把它们
    **deselect** 掉——改上游测试会破坏 zero-diff 规则（UPSTREAM.md 有说明）。
    不跳过的话本地门禁恒红，而恒红的门禁等于没有门禁。

    ``--with pytest-timeout`` 是临时依赖，不写进 vendored 目录的
    pyproject.toml（那会破坏 zero-diff 规则）；单条用例 300 秒封顶，
    与 CI 的 memory job 保持一致。
    """
    argv = ["uv", "run", "--with", "pytest-timeout==2.4.0", "pytest", "-q", "--no-header", "--timeout=300"]
    if IS_WINDOWS:
        argv += [
            "--deselect",
            "tests/test_dashboard_api.py::TestConnect::test_connect_db_not_found",
            "--deselect",
            "tests/test_server.py::test_sqlite_default_and_private_databases",
            "--deselect",
            "tests/test_server.py::test_space_config_picks_sqlite_or_postgres",
            "--deselect",
            "tests/test_server.py::test_sqlite_conflict_compares_actual_file[symlink]",
        ]
    return argv


def build_gates(fast: bool) -> list[Gate]:
    py = _venv_python()
    common = _ci_env()
    gates = [
        Gate("后端 lint（ruff check）", [py, "-m", "ruff", "check", "."], BACKEND, env=common),
        Gate("后端格式（ruff format）", [py, "-m", "ruff", "format", "--check", "."], BACKEND, env=common),
        Gate(
            "后端类型（mypy 棘轮 · app）",
            [py, str(ROOT / "scripts" / "mypy_ratchet.py")],
            ROOT,
            env=common,
        ),
        Gate(
            "后端类型（mypy 棘轮 · tests）",
            [py, str(ROOT / "scripts" / "mypy_ratchet.py"), "--scope", "tests"],
            ROOT,
            env=common,
        ),
        Gate(
            "文档清单一致性",
            [py, str(ROOT / "scripts" / "count_inventory.py"), "--strict"],
            ROOT,
            env=common,
        ),
        Gate(
            "文档与实现一致",
            [py, str(ROOT / "scripts" / "check_docs_contract.py")],
            ROOT,
            env=common,
        ),
        # 验收口径机读化：文档里说「已实现」的能力，必须在 docs/acceptance/spec.json
        # 里登记状态与证据，且各文档口径一致。防止 roadmap / feature 文档 / 功能索引
        # 三处对同一件事给出互斥状态。
        Gate(
            "验收口径一致",
            [py, str(ROOT / "scripts" / "check_acceptance.py")],
            ROOT,
            env=common,
        ),
        Gate(
            "验收口径门禁单测",
            [py, "-m", "pytest", "-q", "--no-header", str(ROOT / "scripts" / "test_acceptance.py")],
            ROOT,
            env=common,
        ),
        Gate(
            "前后端类型契约",
            [py, str(ROOT / "scripts" / "check_api_types.py")],
            ROOT,
            env=common,
        ),
        Gate("SDK lint", [py, "-m", "ruff", "check", str(SDK)], ROOT, env=common),
        Gate("SDK 格式", [py, "-m", "ruff", "format", "--check", str(SDK)], ROOT, env=common),
        # 网关是独立包，但 CI 装依赖时跟 backend 一起（requirements/dev.txt 里
        # 有 -e ../packages/gateway），所以这里复用 backend 的虚拟环境，行为与 CI 一致。
        Gate("网关包 lint", [py, "-m", "ruff", "check", "."], GATEWAY, env=common),
        Gate("网关包类型（mypy）", [py, "-m", "mypy"], GATEWAY, env=common),
        Gate("网关包测试（pytest）", [py, "-m", "pytest", "-q"], GATEWAY, slow=True, env=common),
        # Agent Loop 独立包：同样复用 backend 虚拟环境（requirements 里有 -e ../packages/harness）。
        Gate("Harness 包 lint", [py, "-m", "ruff", "check", "."], HARNESS, env=common),
        Gate("Harness 包类型（mypy）", [py, "-m", "mypy"], HARNESS, env=common),
        Gate("Harness 包测试（pytest）", [py, "-m", "pytest", "-q"], HARNESS, slow=True, env=common),
        # 工作流 DSL 独立包：同样复用 backend 虚拟环境（requirements 里有 -e ../packages/workflow-dsl）。
        Gate("Workflow DSL 包 lint", [py, "-m", "ruff", "check", "."], WORKFLOW_DSL, env=common),
        Gate("Workflow DSL 包类型（mypy）", [py, "-m", "mypy"], WORKFLOW_DSL, env=common),
        Gate("Workflow DSL 包测试（pytest）", [py, "-m", "pytest", "-q"], WORKFLOW_DSL, slow=True, env=common),
        # 记忆包是 vendored 的 octop-memory：自己的 pyproject + 自己的 venv，
        # CI 用 uv（PEP 735 dependency-groups，pip 不认）。
        Gate("记忆包 lint（ruff）", ["uv", "run", "ruff", "check", "src", "tests"], MEMORY, env=common),
        Gate(
            "记忆包格式（ruff format）",
            ["uv", "run", "ruff", "format", "--check", "src", "tests"],
            MEMORY,
            env=common,
        ),
        Gate("记忆包类型（mypy）", ["uv", "run", "mypy"], MEMORY, env=common),
        Gate(
            "记忆包测试（pytest）",
            _memory_pytest_argv(),
            MEMORY,
            slow=True,
            env=common,
        ),
        Gate(
            "前端 lint（biome）",
            [*_npx(), "biome", "ci", ".", "--diagnostic-level=error"],
            FRONTEND,
            env=common,
        ),
        Gate("前端类型与构建", [*_npx(), "tsc", "-b"], FRONTEND, env=common),
        Gate("Rust 构建", ["cargo", "build", "--locked"], RUST_EXECUTOR, env=common),
        Gate(
            "后端测试（pytest）",
            [py, "-m", "pytest", "-q", "--no-header"],
            BACKEND,
            slow=True,
            env=common,
        ),
        # 稳定性专项单独再跑一遍：这组用例会起子进程、强杀进程、抢写锁，
        # 失败时必须一眼看出是稳定性问题，而不是「某个用例挂了」。
        # 与 CI 的 stability job 跑的是同一批文件。
        Gate(
            "稳定性专项（崩溃一致性 + 业务并发）",
            [
                py,
                "-m",
                "pytest",
                "-q",
                "--no-header",
                "tests/platform/test_crash_consistency.py",
                "tests/execution/test_business_concurrency.py",
            ],
            BACKEND,
            slow=True,
            env=common,
        ),
        Gate("前端测试（vitest）", [*_npx(), "vitest", "run"], FRONTEND, slow=True, env=common),
        Gate(
            "Rust 测试（cargo test）",
            ["cargo", "test", "--locked"],
            RUST_EXECUTOR,
            slow=True,
            env=common,
        ),
        Gate(
            "评测套件",
            [py, "-m", "app.evals", "--suite", "evals/baseline.json", "--suite", "evals/tools.json", "--quiet"],
            BACKEND,
            slow=True,
            env=_eval_env(),
        ),
    ]
    if fast:
        gates = [gate for gate in gates if not gate.slow]
    return gates


def apply_fixes() -> None:
    """先自动修能自动修的：格式类问题不值得让人手工改。"""
    py = _venv_python()
    print("— 自动修复 —")
    subprocess.run([py, "-m", "ruff", "check", "--fix", "."], cwd=BACKEND, check=False)
    subprocess.run([py, "-m", "ruff", "format", "."], cwd=BACKEND, check=False)
    subprocess.run([py, "-m", "ruff", "format", str(SDK)], cwd=ROOT, check=False)
    subprocess.run([*_npx(), "biome", "format", "--write", "."], cwd=FRONTEND, check=False)
    print()


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="跑完本地所有门禁")
    parser.add_argument("--fast", action="store_true", help="跳过 pytest / vitest / cargo test")
    parser.add_argument("--fix", action="store_true", help="先自动修格式类问题再检查")
    parser.add_argument("--json-report", type=Path, help="写出供 CI 和 AI 使用的 JSON 结果")
    args = parser.parse_args(argv)

    for tool in ("cargo", "node", "uv"):
        if shutil.which(tool) is None:
            print(f"找不到 {tool}，先装好再跑（或只用 --fast 跳过相关门禁）", file=sys.stderr)
            return 1

    if args.fix:
        apply_fixes()

    gates = build_gates(args.fast)
    def print_result(result: GateResult) -> None:
        status = "PASS" if result.passed else "FAIL"
        print(f"[{status}] {result.name}  ({result.elapsed_seconds:.1f}s)")
        if result.error:
            print(f"  {result.error}")

    summary = GateRunner().run(gates, on_result=print_result)
    if args.json_report is not None:
        write_json_report(summary, args.json_report)

    print()
    if summary.failed:
        print(f"{len(summary.failed)}/{len(gates)} 道门禁没过：")
        for result in summary.failed:
            print(f"  - {result.name}")
        print("\n下一道门禁在 CI 里也是 skipped 状态——修好这一道再推，")
        print("否则「CI 红 → 没人看 → 继续提交」会让失败集合越来越大。")
        return summary.exit_code
    print(f"全部 {len(gates)} 道门禁通过。")
    print("注意：MySQL 那条（真实 MySQL 8 迁移）本地跑不了，只有 CI 的 mysql job 会验。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
