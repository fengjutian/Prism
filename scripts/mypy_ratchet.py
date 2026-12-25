#!/usr/bin/env python3
"""mypy 棘轮：把存量类型错误钉成基线，只许变少，不许变多。

`backend/` 有 8 万多行 Python，历史上没有静态类型检查关卡——直接开一个
「必须 0 错误」的 mypy 会一次红掉几百条，没人会去修，最后就是关掉。所以这里用
棘轮（ratchet）：

* 基线记录**每个文件**的错误条数，不是只记总数。只记总数的话，「修好 A 文件 3 条、
  又在 B 文件写坏 3 条」总数不变，等于没守住。
* 任何文件比基线多一条就失败；总数比基线少则提示可以 `--write` 收紧。
* 新文件出错 = 该文件不在基线里、条数 > 0，同样失败。

基线与 mypy 版本强相关（同一个文件在不同版本下报错条数会变），所以
`requirements/dev.txt` 里的 mypy 必须与基线生成时一致；升级 mypy 时用 `--write`
重新生成并在 commit message 里说明条数变化。

用法：
    python scripts/mypy_ratchet.py                    # 校验 app（默认）
    python scripts/mypy_ratchet.py --scope tests      # 校验 tests
    python scripts/mypy_ratchet.py --write            # 重新生成该作用域的基线
    python scripts/mypy_ratchet.py --baseline path/to/baseline.json

两个作用域各自一条基线：`app`（产品代码，优先清零）与 `tests`（测试代码，单独冻结，
免得写测试时可以随便不写类型）。分开放，是为了让「产品代码干净了」和「测试代码干净了」
是两件可以分别宣布的事。
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

# Windows 控制台默认按 cp936 编码，中文提示会变成乱码；CI 是 UTF-8，显式统一
for stream in (sys.stdout, sys.stderr):
    with contextlib.suppress(AttributeError, OSError):
        stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
#: 作用域白名单：每个作用域一条独立基线
SCOPES = ("app", "tests")
DEFAULT_SCOPE = "app"


def baseline_path(scope: str) -> Path:
    """`app` 沿用原文件名，其余作用域加后缀，避免动到已有基线。"""
    suffix = "" if scope == DEFAULT_SCOPE else f"-{scope}"
    return ROOT / "scripts" / f"mypy-ratchet-baseline{suffix}.json"

#: `app/api/v1/agents.py:42: error: ...  [arg-type]`
#: 注意 mypy 在 Windows 上输出反斜杠路径，比对前统一成正斜杠。
ERROR_RE = re.compile(
    r"^(?P<path>.+?):(?P<line>\d+):(?: (?P<col>\d+):)? error: (?P<msg>.*?)(?:  \[(?P<code>[\w-]+)\])?$"
)


def find_mypy() -> list[str]:
    """优先用 backend/.venv 里的 mypy，保证与基线同版本。"""
    for candidate in (
        BACKEND / ".venv" / "Scripts" / "mypy.exe",
        BACKEND / ".venv" / "bin" / "mypy",
    ):
        if candidate.exists():
            return [str(candidate)]
    found = shutil.which("mypy")
    if found:
        return [found]
    return [sys.executable, "-m", "mypy"]


def run_mypy(scope: str) -> tuple[int, str]:
    env = dict(os.environ)
    # 中文注释 / 报错在不同控制台编码下会炸，且颜色码会污染解析
    env["PYTHONUTF8"] = "1"
    env["MYPY_FORCE_COLOR"] = "0"
    env["NO_COLOR"] = "1"
    cmd = [
        *find_mypy(),
        scope,
        "--ignore-missing-imports",
        "--no-error-summary",
        "--show-error-codes",
        "--no-pretty",
        "--no-color-output",
    ]
    proc = subprocess.run(
        cmd,
        cwd=BACKEND,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def collect(output: str) -> tuple[Counter[str], Counter[str]]:
    """返回 (每文件错误数, 每错误码错误数)。"""
    per_file: Counter[str] = Counter()
    per_code: Counter[str] = Counter()
    for raw in output.splitlines():
        line = raw.rstrip()
        if ": error: " not in line:
            continue
        match = ERROR_RE.match(line)
        if not match:
            # 解析不了就当硬失败，不要静默丢掉——否则棘轮会「看起来通过了」
            raise SystemExit(f"无法解析 mypy 输出行：{line!r}")
        path = match.group("path").replace("\\", "/")
        # 只关心 backend 内的相对路径；mypy 有时给绝对路径
        path = path.removeprefix(str(BACKEND).replace("\\", "/") + "/")
        per_file[path] += 1
        per_code[match.group("code") or "no-code"] += 1
    return per_file, per_code


def load_baseline(path: Path) -> dict:
    if not path.exists():
        raise SystemExit(f"基线文件不存在：{path.relative_to(ROOT)}（先跑 --write 生成）")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write_baseline(path: Path, per_file: Counter[str], per_code: Counter[str]) -> None:
    payload = {
        "mypy_version": _mypy_version(),
        "total": sum(per_file.values()),
        "by_code": dict(sorted(per_code.items(), key=lambda kv: (-kv[1], kv[0]))),
        "files": dict(sorted(per_file.items())),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _mypy_version() -> str:
    try:
        out = subprocess.run(
            [*find_mypy(), "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        ).stdout
    except OSError:
        return "unknown"
    return out.strip() or "unknown"


def main() -> int:
    parser = argparse.ArgumentParser(description="mypy 存量错误棘轮")
    parser.add_argument("--write", action="store_true", help="用当前结果重写基线")
    parser.add_argument("--scope", choices=SCOPES, default=DEFAULT_SCOPE, help="app（默认）或 tests")
    parser.add_argument("--baseline", type=Path, default=None, help="基线文件路径（默认按 scope 推导）")
    args = parser.parse_args()
    target_baseline = args.baseline or baseline_path(args.scope)

    code, output = run_mypy(args.scope)
    if code == 2 and "error: " not in output:
        # mypy 自身没跑起来（参数错误 / 缺依赖），别把它误报成「类型错误变多了」
        print(output.strip()[:2000], file=sys.stderr)
        print("mypy 未能运行，检查解释器与依赖。", file=sys.stderr)
        return 2

    per_file, per_code = collect(output)
    total = sum(per_file.values())

    if args.write:
        write_baseline(target_baseline, per_file, per_code)
        print(f"已写入基线 {target_baseline.relative_to(ROOT)}：{total} 条错误 / {len(per_file)} 个文件")
        return 0

    baseline = load_baseline(target_baseline)
    base_files: dict[str, int] = baseline.get("files", {})
    base_total = int(baseline.get("total", sum(base_files.values())))

    regressions: list[tuple[str, int, int]] = []
    for path, count in sorted(per_file.items()):
        before = base_files.get(path, 0)
        if count > before:
            regressions.append((path, before, count))
    for path, before in sorted(base_files.items()):
        if path not in per_file and before > 0:
            pass  # 文件被删或已修干净，属于改进，不报错

    if regressions:
        print("mypy 类型错误比基线多——棘轮只许变少，不许变多。", file=sys.stderr)
        for path, before, now in regressions:
            delta = now - before
            print(f"  {path}: {before} -> {now} (+{delta})", file=sys.stderr)
        print(
            f"\n合计：基线 {base_total} 条，当前 {total} 条（+{total - base_total}）。"
            "\n修掉这些新增错误，或者先在本地把它们改干净；确认是基线下调后"
            "可用 --write 收紧（不要用它放过新增错误）。",
            file=sys.stderr,
        )
        return 1

    if total < base_total:
        print(
            f"mypy 棘轮通过，并且比基线少了 {base_total - total} 条"
            f"（{base_total} -> {total}）。可以跑 --write 收紧基线。"
        )
        return 0

    print(f"mypy 棘轮通过：{total} 条存量错误，{len(per_file)} 个文件，与基线一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
