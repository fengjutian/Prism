"""统计 docs/features/octop-feature-inventory.md 里各状态的条数。

inventory 里的表格会随实现推进不断打勾；手数容易出错，所以留一个脚本，
改完表格重跑一次，把 §15 的数字对齐。

用法：
    python scripts/count_inventory.py            # 打印汇总
    python scripts/count_inventory.py --strict   # 汇总与 §15 不符时退出码 1（可进 CI）
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "features" / "octop-feature-inventory.md"

STATUS = (("\u2705", "ok"), ("\U0001f7e1", "partial"), ("\u274c", "missing"))
SKIP_SECTIONS = ("0.", "15.", "16.", "17.", "18.")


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


def declared_totals() -> dict[str, int] | None:
    """从 §15 的表格里读出「已有 / 部分 / 没有」三个数字。"""
    text = DOC.read_text(encoding="utf-8")
    numbers: dict[str, int] = {}
    for mark, key in (("\u2705", "ok"), ("\U0001f7e1", "partial"), ("\u274c", "missing")):
        match = re.search(rf"^\| {mark}[^|]*\| (\d+) \|", text, re.MULTILINE)
        if match:
            numbers[key] = int(match.group(1))
    return numbers if len(numbers) == 3 else None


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

    per_section, total = collect()
    for name, counts in per_section.items():
        if name.startswith(SKIP_SECTIONS):
            continue
        print(f"{name:<20} ok={counts['ok']:>3}  partial={counts['partial']:>3}  missing={counts['missing']:>3}")

    print("-" * 52)
    print(f"合计: ok={total['ok']}  partial={total['partial']}  missing={total['missing']}  "
          f"共 {sum(total.values())} 条")

    declared = declared_totals()
    if declared:
        print(f"§15 声明: ok={declared['ok']}  partial={declared['partial']}  missing={declared['missing']}")
        mismatch = {key: (declared[key], total[key]) for key in total if declared[key] != total[key]}
        if mismatch:
            print(f"不一致（声明 vs 实际）: {mismatch}")
            if "--strict" in argv:
                return 1
        else:
            print("一致 ✅")

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
