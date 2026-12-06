#!/usr/bin/env python3
"""生成 frontend/src/api/contract.ts：把每个手写 TS 类型与后端 schema 做编译期断言。

断言方向是 `Schema extends Frontend`：
后端返回的结构，前端类型必须能安全接收。前端比后端严格（枚举收窄、元组、
必填）时断言失败——这类差异要么修前端类型，要么修后端 schema。

已知不一致放在 api-contract-baseline.json 里，生成时用 `@ts-expect-error`
标记；每个条目必须带一句原因，生成器会把它写进 contract.ts 的注释，CI 失败时
一眼能看出为什么留着。这样一旦某条修好，tsc 会报「未使用的
@ts-expect-error」，强制把它从 baseline 删掉（棘轮）。

用法：
    python scripts/gen_api_contract.py                 # 按现有 baseline 生成
    python scripts/gen_api_contract.py --update-baseline  # 跑一次 tsc，自动记录失败项
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TYPES_TS = ROOT / "frontend" / "src" / "types.ts"
CONTRACT_TS = ROOT / "frontend" / "src" / "api" / "contract.ts"
BASELINE = ROOT / "scripts" / "api-contract-baseline.json"
FRONTEND = ROOT / "frontend"
BASELINE_COMMENT = (
    "已知与后端 schema 形状不一致的前端类型，值是原因。"
    "修好后 tsc 会报未使用的 @ts-expect-error，届时删掉对应条目。"
)
BASELINE_PLACEHOLDER = "TODO: 补充与后端 schema 不一致的原因"


def load_schemas() -> set[str]:
    sys.path.insert(0, str(ROOT / "backend"))
    from app.main import app

    return set(app.openapi()["components"]["schemas"])


def parse_interfaces(text: str) -> list[str]:
    names: list[str] = []
    for match in re.finditer(r"^export interface (\w+)\s*\{", text, re.M):
        names.append(match.group(1))
    return names


def pairs() -> list[tuple[str, str]]:
    schemas = load_schemas()
    names = parse_interfaces(TYPES_TS.read_text(encoding="utf-8"))
    out = []
    for name in names:
        target = name if name in schemas else f"{name}Read"
        if target in schemas:
            out.append((name, target))
    return sorted(out)


def read_baseline() -> dict[str, str]:
    if not BASELINE.exists():
        return {}
    data = json.loads(BASELINE.read_text(encoding="utf-8"))
    raw = data.get("knownMismatches", {})
    if isinstance(raw, list):  # 兼容旧的纯数组格式
        return dict.fromkeys(raw, BASELINE_PLACEHOLDER)
    return {name: str(reason) for name, reason in raw.items()}


def one_line(text: str) -> str:
    return " ".join(str(text).split()) or BASELINE_PLACEHOLDER


def render(all_pairs: list[tuple[str, str]], baseline: dict[str, str]) -> tuple[str, dict[int, str]]:
    header = [
        "// 由 scripts/gen_api_contract.py 生成，不要手改。",
        "//",
        "// 每条断言表达：后端 schema 的返回值必须能被前端类型安全接收。",
        "// 带 @ts-expect-error 的是已知不一致（见 scripts/api-contract-baseline.json，",
        "// 每条都写了原因）；修好之后 tsc 会报「未使用的 @ts-expect-error」，",
        "// 提示把它从 baseline 删掉。",
        'import type {components} from "./schema";',
        # 逐个换行：这一行有 120+ 个类型名，写成一行 biome 会判「格式不符」，
        # 而 CI 在生成后只做 `biome format --write`，本地却会先看到红。
        "import type {",
        *(f"  {name}," for name, _ in all_pairs),
        '} from "../types";',
        "",
        'type S = components["schemas"];',
        "type Expect<T extends true> = T;",
        "type Extends<A, B> = A extends B ? true : false;",
        "// FastAPI 的 response_model 一定会输出带默认值的字段，schema 里的 optional",
        "// 是「入参可省」而不是「响应可缺」；比较前把 undefined 递归剥掉。",
        # 单行：biome 的打印结果就是单行，写成多行会让 `biome ci` 在本地报格式不符。
        "type DeepDefined<T> = T extends (infer U)[] ? DeepDefined<U>[] : T extends object ? "
        "{[K in keyof T]-?: DeepDefined<Exclude<T[K], undefined>>} : T;",
        "",
    ]
    body: list[str] = []
    line_to_name: dict[int, str] = {}
    for name, target in all_pairs:
        if name in baseline:
            body.append(f"// @ts-expect-error baseline: {name} — {one_line(baseline[name])}")
        line_to_name[len(header) + len(body) + 1] = name
        body.append(f'type _{name} = Expect<Extends<DeepDefined<S["{target}"]>, {name}>>;')
    return "\n".join(header + body) + "\n", line_to_name


def run_tsc() -> str:
    npx = "npx.cmd" if sys.platform == "win32" else "npx"
    proc = subprocess.run(
        [npx, "tsc", "-b"],
        cwd=FRONTEND,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.stdout + proc.stderr


def main() -> int:
    all_pairs = pairs()
    baseline = read_baseline()

    if "--update-baseline" in sys.argv:
        text, line_to_name = render(all_pairs, {})
        CONTRACT_TS.parent.mkdir(parents=True, exist_ok=True)
        # newline="\n"：Windows 下默认按 os.linesep 写 CRLF，会让 biome 的
        # 格式检查在本地报一整片「每行都变了」，CI 在 Linux 上却看不出来。
        CONTRACT_TS.write_text(text, encoding="utf-8", newline="\n")
        output = run_tsc()
        failing = set()
        for match in re.finditer(r"contract\.ts\((\d+),", output):
            name = line_to_name.get(int(match.group(1)))
            if name:
                failing.add(name)
        previous = baseline
        # 原因由人维护：已有条目保留原原因，新出现的先填 TODO 并在输出里点名。
        baseline = {name: previous.get(name) or BASELINE_PLACEHOLDER for name in sorted(failing)}
        BASELINE.write_text(
            json.dumps(
                {
                    "_comment": BASELINE_COMMENT,
                    "knownMismatches": baseline,
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        print(f"baseline updated: {len(baseline)} mismatches of {len(all_pairs)} pairs")
        missing = [name for name, reason in baseline.items() if reason == BASELINE_PLACEHOLDER]
        if missing:
            print(f"needs a reason: {', '.join(missing)}")

    text, _ = render(all_pairs, baseline)
    CONTRACT_TS.parent.mkdir(parents=True, exist_ok=True)
    CONTRACT_TS.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {CONTRACT_TS} ({len(all_pairs)} assertions, {len(baseline)} baselined)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
