#!/usr/bin/env python3
"""把一份 JSON 图表规格渲染成 PNG / SVG（镜像内离线，不联网）。

为什么是「脚本 + 规格」而不是让模型自己写 matplotlib：

- 中文字体、配色、网格、轴截断这些细节，模型每次都写得不一样，且写错时**看不出来**
  （渲染出来才发现是方块）；
- 规格是数据：`chart.render` 之前想要的结构化输入这里都有，但不必新增一条工具面——
  它仍然走 `office.exec`，产物照样进 `/workspace/output/` 被收集、照样受执行器安全模型约束；
- 规格可校验：列宽不一致、非数字、未知图型在渲染前就报错，不会画出一张"看起来对"的图。

用法：

    python3 render_chart.py --check                      # 环境有没有 matplotlib / 中文字体
    python3 render_chart.py spec.json /workspace/output/chart.png

规格（spec.json）：

    {
      "kind": "bar",                       # bar | line | area | stacked_bar | pie | scatter
      "columns": ["月份", "营收", "成本"],   # 第一列是类别/时间轴
      "rows": [["1月", 120, 80], ["2月", 150, 96]],
      "series": ["营收", "成本"],           # 可选，默认取第一列以外的全部
      "x": "月份",                          # 可选，默认 columns[0]
      "title": "2026 Q3 营收", "subtitle": "单位：万元",
      "theme": "corp",                     # corp | neutral
      "size": {"width_in": 8, "height_in": 4.5},
      "labels": false,                     # 是否给柱/点标数值
      "output": {"dpi": 200, "transparent": false}
    }

退出码：0 成功；1 环境缺依赖；2 规格不合法。
"""

from __future__ import annotations

import argparse
import json
import sys
from functools import partial
from importlib import import_module
from pathlib import Path

_load_font_manager = partial(import_module, "matplotlib.font_manager")
_load_matplotlib = partial(import_module, "matplotlib")
_load_pyplot = partial(import_module, "matplotlib.pyplot")


KINDS = ("bar", "line", "area", "stacked_bar", "pie", "scatter")
FORMATS = {".png": "png", ".svg": "svg"}

# corp 主题：与 Office 模板同一个主色（深蓝 1F4E79），图表贴进 PPT 不会像两种风格。
THEMES = {
    "corp": ["#1F4E79", "#4E79A7", "#A0CBE8", "#F28E2B", "#59A14F", "#B07AA1"],
    "neutral": ["#4D4D4D", "#8C8C8C", "#B3B3B3", "#D9D9D9", "#F0F0F0", "#737373"],
}

# 中文优先，缺字体时按顺序回落；命中不了会在这里显式警告，而不是画成方块。
CJK_FONTS = ["Noto Sans CJK SC", "Source Han Sans SC", "Microsoft YaHei", "PingFang SC", "DejaVu Sans"]

MAX_ROWS = 500
MAX_SERIES = 8
MIN_INCHES, MAX_INCHES = 2.0, 16.0


class SpecError(ValueError):
    """规格不合法（退出码 2）。"""


# ---------------------------------------------------------------------------
# 规格校验（不需要 matplotlib，所以能在缺依赖的环境里先测）
# ---------------------------------------------------------------------------


def _as_number(value, *, column: str, row_index: int) -> float:
    if isinstance(value, bool) or value is None:
        raise SpecError(f"第 {row_index} 行 {column} 不是数字：{value!r}")
    if isinstance(value, int | float):
        return float(value)
    text = str(value).strip().replace(",", "").replace("%", "")
    try:
        return float(text)
    except ValueError as exc:
        raise SpecError(f"第 {row_index} 行 {column} 不是数字：{value!r}") from exc


def validate_spec(spec: dict) -> dict:
    """校验并归一化规格。返回只含渲染所需字段的 dict。"""
    if not isinstance(spec, dict):
        raise SpecError("规格必须是 JSON 对象")

    kind = str(spec.get("kind") or "").strip()
    if kind not in KINDS:
        raise SpecError(f"kind 必须是 {' / '.join(KINDS)} 之一，收到 {kind!r}")

    columns = spec.get("columns")
    rows = spec.get("rows")
    if not isinstance(columns, list) or len(columns) < 2:
        raise SpecError("columns 至少要有两列：第一列是类别/时间轴，其余是数值")
    if not isinstance(rows, list) or not rows:
        raise SpecError("rows 不能为空")
    if len(rows) > MAX_ROWS:
        raise SpecError(f"rows 最多 {MAX_ROWS} 行，收到 {len(rows)} 行（超过就聚合，不要把原始明细塞进来）")

    column_names = [str(name) for name in columns]
    for row_index, row in enumerate(rows, start=1):
        if not isinstance(row, list) or len(row) != len(column_names):
            actual = len(row) if isinstance(row, list) else "?"
            raise SpecError(f"第 {row_index} 行有 {actual} 列，表头是 {len(column_names)} 列")

    series = spec.get("series")
    if series is None:
        series = column_names[1:]
    if not isinstance(series, list) or not series:
        raise SpecError("series 不能为空")
    if len(series) > MAX_SERIES:
        raise SpecError(f"series 最多 {MAX_SERIES} 条，收到 {len(series)} 条（线太多就没人看得懂）")
    unknown = [name for name in series if str(name) not in column_names[1:]]
    if unknown:
        raise SpecError(f"series 里有表头没定义的列：{unknown}")
    if kind == "pie" and len(series) != 1:
        raise SpecError("pie 只支持一条 series（多列请拆成多张图）")

    x_name = str(spec.get("x") or column_names[0])
    if x_name not in column_names:
        raise SpecError(f"x={x_name!r} 不在表头里")

    categories = [str(row[column_names.index(x_name)]) for row in rows]
    values = {
        str(name): [_as_number(row[column_names.index(str(name))], column=str(name), row_index=index)
                    for index, row in enumerate(rows, start=1)]
        for name in series
    }

    size = spec.get("size") or {}
    width = float(size.get("width_in", 8.0))
    height = float(size.get("height_in", 4.5))
    for label, value in (("width_in", width), ("height_in", height)):
        if not MIN_INCHES <= value <= MAX_INCHES:
            raise SpecError(f"{label} 必须在 {MIN_INCHES}–{MAX_INCHES} 英寸之间，收到 {value}")

    theme = str(spec.get("theme") or "corp")
    if theme not in THEMES:
        raise SpecError(f"theme 必须是 {' / '.join(THEMES)} 之一，收到 {theme!r}")

    output = spec.get("output") or {}
    dpi = int(output.get("dpi", 200))
    if not 72 <= dpi <= 600:
        raise SpecError(f"dpi 必须在 72–600 之间，收到 {dpi}")

    return {
        "kind": kind,
        "series": [str(name) for name in series],
        "x_name": x_name,
        "categories": categories,
        "values": values,
        "title": str(spec.get("title") or "").strip(),
        "subtitle": str(spec.get("subtitle") or "").strip(),
        "theme": theme,
        "width_in": width,
        "height_in": height,
        "labels": bool(spec.get("labels", False)),
        "dpi": dpi,
        "transparent": bool(output.get("transparent", False)),
    }


# ---------------------------------------------------------------------------
# 环境探测
# ---------------------------------------------------------------------------


def matplotlib_available() -> tuple[bool, str]:
    """返回 (是否可用, 说明)。缺依赖时说明里写清装什么。"""
    try:
        _load_matplotlib()
    except ImportError:
        return False, "matplotlib 未安装（镜像里加 --build-arg CHARTS=on，或 pip install matplotlib）"
    return True, "matplotlib 可用"


def font_available() -> tuple[bool, str]:
    try:
        font_manager = _load_font_manager()
    except ImportError:  # pragma: no cover - 与上一条同源
        return False, "matplotlib 未安装"
    names = {font.name for font in font_manager.fontManager.ttflist}
    for candidate in CJK_FONTS:
        if candidate in names:
            return True, f"中文字体可用：{candidate}"
    return False, "没找到中文字体（镜像里装 fonts-noto-cjk；否则中文会是方块）"


def check() -> int:
    ok, detail = matplotlib_available()
    if not ok:
        print(f"charts unavailable: {detail}")
        return 1
    font_ok, font_detail = font_available()
    if not font_ok:
        print(f"charts partly available: {detail}；{font_detail}")
        return 1
    print(f"charts available: {detail}；{font_detail}")
    return 0


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------


def _configure_style(plt, theme: str) -> str:
    """设置中文字体与配色，返回实际用到的字体名。"""
    font_manager = _load_font_manager()

    names = {font.name for font in font_manager.fontManager.ttflist}
    chosen = next((name for name in CJK_FONTS if name in names), "DejaVu Sans")
    plt.rcParams["font.sans-serif"] = [chosen, *CJK_FONTS]
    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["axes.unicode_minus"] = False
    plt.rcParams["axes.spines.top"] = False
    plt.rcParams["axes.spines.right"] = False
    plt.rcParams["axes.edgecolor"] = "#C9CFD6"
    plt.rcParams["axes.grid"] = True
    # 网格必须在柱/线下面：默认 False 会把浅色网格画在柱子上，看起来像柱子被切成几段。
    plt.rcParams["axes.axisbelow"] = True
    plt.rcParams["grid.color"] = "#E6EAEF"
    plt.rcParams["grid.linewidth"] = 0.8
    return chosen


def read_spec(path: Path) -> dict:
    """读规格文件。用 utf-8-sig：Windows 上导出/另存的文件常带 BOM。"""
    return json.loads(path.read_text(encoding="utf-8-sig"))


def render(spec: dict, output_path: Path) -> Path:
    ok, detail = matplotlib_available()
    if not ok:
        raise RuntimeError(detail)

    matplotlib = _load_matplotlib()

    matplotlib.use("Agg")
    plt = _load_pyplot()

    spec = validate_spec(spec)
    _configure_style(plt, spec["theme"])
    palette = THEMES[spec["theme"]]

    fig, ax = plt.subplots(figsize=(spec["width_in"], spec["height_in"]), dpi=spec["dpi"])
    categories = spec["categories"]
    positions = range(len(categories))
    kind = spec["kind"]
    series = spec["series"]

    if kind == "pie":
        ax.clear()
        ax.grid(False)
        ax.pie(
            spec["values"][series[0]],
            labels=categories,
            autopct="%1.1f%%",
            colors=palette[: len(categories)],
            wedgeprops={"linewidth": 0.8, "edgecolor": "white"},
            startangle=90,
        )
        ax.axis("equal")
    elif kind == "scatter":
        for index, name in enumerate(series):
            ax.scatter(
                list(positions)[: len(spec["values"][name])],
                spec["values"][name],
                label=name,
                color=palette[index % len(palette)],
                s=42,
                edgecolors="white",
                linewidths=0.6,
            )
    elif kind in ("line", "area"):
        for index, name in enumerate(series):
            ax.plot(
                list(positions),
                spec["values"][name],
                label=name,
                color=palette[index % len(palette)],
                linewidth=2.0,
                marker="o" if kind == "line" and len(categories) <= 12 else None,
                markersize=4,
            )
            if kind == "area":
                ax.fill_between(
                    list(positions),
                    spec["values"][name],
                    color=palette[index % len(palette)],
                    alpha=0.18,
                )
    elif kind == "stacked_bar":
        bottom = [0.0] * len(categories)
        for index, name in enumerate(series):
            values = spec["values"][name]
            ax.bar(
                list(positions),
                values,
                bottom=bottom,
                label=name,
                color=palette[index % len(palette)],
                width=0.6,
            )
            bottom = [base + value for base, value in zip(bottom, values, strict=True)]
    else:  # bar
        width = 0.8 / len(series)
        for index, name in enumerate(series):
            offsets = [pos - 0.4 + width * (index + 0.5) for pos in positions]
            ax.bar(
                offsets,
                spec["values"][name],
                width=width * 0.92,
                label=name,
                color=palette[index % len(palette)],
            )
        ax.set_xticks(list(positions))

    if kind != "pie":
        if kind != "scatter":
            ax.set_xticks(list(positions))
            ax.set_xticklabels(categories)
        if len(categories) > 8:
            for label in ax.get_xticklabels():
                label.set_rotation(30)
                label.set_horizontalalignment("right")
        if spec["title"]:
            ax.set_title(spec["title"], fontsize=14, fontweight="bold", color="#1F2933", pad=12)
        if spec["subtitle"]:
            ax.text(
                0.0,
                1.02,
                spec["subtitle"],
                transform=ax.transAxes,
                fontsize=9,
                color="#6B7280",
                ha="left",
                va="bottom",
            )
        if len(series) > 1:
            ax.legend(frameon=False, fontsize=9)
        if spec["labels"]:
            for name in series:
                for pos, value in zip(positions, spec["values"][name], strict=True):
                    ax.annotate(
                        f"{value:g}",
                        (pos, value),
                        textcoords="offset points",
                        xytext=(0, 4),
                        ha="center",
                        fontsize=8,
                    )

    fig.tight_layout()

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fmt = FORMATS.get(output_path.suffix.lower(), "png")
    fig.savefig(output_path, format=fmt, dpi=spec["dpi"], transparent=spec["transparent"])
    plt.close(fig)
    return output_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把 JSON 规格渲染成图表")
    parser.add_argument("spec", nargs="?", help="规格 JSON 路径")
    parser.add_argument("output", nargs="?", help="输出路径（.png / .svg）")
    parser.add_argument("--check", action="store_true", help="只检查环境是否具备渲染能力")
    args = parser.parse_args(argv)

    if args.check:
        return check()
    if not args.spec or not args.output:
        parser.error("需要规格路径与输出路径（或使用 --check）")

    try:
        spec = read_spec(Path(args.spec))
        validate_spec(spec)
    except SpecError as exc:
        print(f"spec invalid: {exc}")
        return 2
    except (OSError, json.JSONDecodeError) as exc:
        print(f"spec unreadable: {exc}")
        return 2

    output = Path(args.output)
    if output.suffix.lower() not in FORMATS:
        print(f"output must be one of {sorted(FORMATS)}")
        return 2

    try:
        written = render(spec, output)
    except RuntimeError as exc:
        print(f"charts unavailable: {exc}")
        return 1
    print(f"chart: {written} ({written.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
