"""图表渲染器：规格校验、环境探测、与被引用路径的一致性。

渲染器在镜像里（`docker/executor-office/charts/render_chart.py`），不新增工具面——
它走 `office.exec`。所以这里测三件事：

1. **规格校验**在缺 matplotlib 的机器上也能跑（导入是懒的），错误信息要说人话；
2. `--check` 在缺依赖时**明确说缺什么**，而不是渲染时崩；
3. 路径在「后端常量 / 技能正文 / Dockerfile」三处一致。
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from PIL import Image
from pptx import Presentation

from app.services.skills_catalog.skill_paths import render_skill_paths
from app.services.tooling.office.shared import charts as office_charts

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "docker" / "executor-office" / "charts" / "render_chart.py"
DOCKERFILE = REPO_ROOT / "docker" / "executor-office" / "Dockerfile"
SKILL = REPO_ROOT / "backend" / "app" / "builtin_skills" / "chart-authoring" / "SKILL.md"


def _load_script():
    spec = importlib.util.spec_from_file_location("render_chart_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _has_matplotlib() -> bool:
    return importlib.util.find_spec("matplotlib") is not None


def _spec(**overrides) -> dict:
    spec = {
        "kind": "bar",
        "columns": ["月份", "营收", "成本"],
        "rows": [["1月", 120, 80], ["2月", 150, 96]],
        "title": "Q1",
        "subtitle": "单位：万元",
    }
    spec.update(overrides)
    return spec


# ---------------------------------------------------------------------------
# 路径一致性
# ---------------------------------------------------------------------------


def test_render_script_path_is_consistent_across_skill_dockerfile_and_code():
    skill_text = render_skill_paths(SKILL.read_text(encoding="utf-8"))
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")

    assert SCRIPT.is_file()
    assert office_charts.CHART_RENDER_SCRIPT in skill_text
    assert office_charts.CHART_RENDER_SCRIPT in dockerfile
    assert "docker/executor-office/charts/render_chart.py" in dockerfile
    # 图表是可选能力：默认不装 matplotlib，要靠 build-arg 打开
    assert "ARG CHARTS=off" in dockerfile
    assert "matplotlib" in dockerfile


def test_skill_references_the_spec_contract_fields():
    """技能正文必须写清字段与退出码，否则模型只能猜规格。"""
    text = render_skill_paths(SKILL.read_text(encoding="utf-8"))
    for field in ("kind", "columns", "rows", "series", "theme", "dpi"):
        assert f"`{field}`" in text
    # 数字纪律：不编数据
    assert "不要编" in text
    # 没开图表能力时不许自己写 matplotlib 顶替
    assert "不要**自己手写 matplotlib" in text or "不要自己手写 matplotlib" in text


# ---------------------------------------------------------------------------
# 规格校验（不需要 matplotlib）
# ---------------------------------------------------------------------------


def test_valid_spec_is_normalized():
    module = _load_script()
    normalized = module.validate_spec(_spec())

    assert normalized["kind"] == "bar"
    assert normalized["categories"] == ["1月", "2月"]
    assert normalized["series"] == ["营收", "成本"]
    assert normalized["values"]["营收"] == [120.0, 150.0]
    assert normalized["dpi"] == 200


def test_numeric_strings_and_thousands_separators_are_accepted():
    module = _load_script()
    normalized = module.validate_spec(_spec(rows=[["1月", "1,200", "80"], ["2月", "150.5", "96"]]))
    assert normalized["values"]["营收"] == [1200.0, 150.5]


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"kind": "donut"}, "kind"),
        ({"rows": []}, "rows"),
        ({"rows": [["1月", 120]]}, "列"),
        ({"rows": [["1月", 120, "abc"]]}, "不是数字"),
        ({"series": ["营收", "不存在"]}, "表头没定义"),
        ({"series": []}, "series"),
        ({"x": "季度"}, "不在表头"),
        ({"kind": "pie"}, "pie 只支持一条 series"),
        ({"size": {"width_in": 99}}, "width_in"),
        ({"output": {"dpi": 5}}, "dpi"),
        ({"theme": "dark"}, "theme"),
        ({"rows": [["r"]] * 501}, "最多"),
    ],
)
def test_invalid_specs_are_rejected_with_a_readable_reason(overrides, expected):
    module = _load_script()
    with pytest.raises(module.SpecError) as exc:
        module.validate_spec(_spec(**overrides))
    assert expected in str(exc.value)


def test_pie_requires_single_series_even_when_series_omitted():
    module = _load_script()
    with pytest.raises(module.SpecError):
        module.validate_spec({"kind": "pie", "columns": ["类别", "A", "B"], "rows": [["x", 1, 2]]})


# ---------------------------------------------------------------------------
# 环境探测与 CLI
# ---------------------------------------------------------------------------


def test_check_reports_missing_matplotlib_with_install_hint(monkeypatch, capsys):
    module = _load_script()
    monkeypatch.setattr(module, "matplotlib_available", lambda: (False, "matplotlib 未安装（演示）"))

    assert module.main(["--check"]) == 1
    out = capsys.readouterr().out
    assert "unavailable" in out
    assert "matplotlib" in out


def test_check_reports_available_when_both_deps_present(monkeypatch, capsys):
    module = _load_script()
    monkeypatch.setattr(module, "matplotlib_available", lambda: (True, "matplotlib 可用"))
    monkeypatch.setattr(module, "font_available", lambda: (True, "中文字体可用：Noto Sans CJK SC"))

    assert module.main(["--check"]) == 0
    assert "charts available" in capsys.readouterr().out


def test_check_warns_when_cjk_font_is_missing(monkeypatch, capsys):
    """字体缺失不算"不可用但不能静默"：否则交付的中文图会是方块。"""
    module = _load_script()
    monkeypatch.setattr(module, "matplotlib_available", lambda: (True, "matplotlib 可用"))
    monkeypatch.setattr(module, "font_available", lambda: (False, "没找到中文字体"))

    assert module.main(["--check"]) == 1
    assert "中文字体" in capsys.readouterr().out


def test_invalid_spec_exits_with_code_2(tmp_path, capsys):
    module = _load_script()
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps({"kind": "nope"}), encoding="utf-8")

    assert module.main([str(spec_path), str(tmp_path / "out.png")]) == 2
    assert "spec invalid" in capsys.readouterr().out


def test_spec_file_with_bom_is_still_readable(tmp_path, capsys):
    """Windows 上导出的 JSON 常带 BOM；读不了就等于这条链路在中文环境里断掉。"""
    module = _load_script()
    spec_path = tmp_path / "spec.json"
    spec_path.write_bytes(b"\xef\xbb\xbf" + b'{"kind":"bar"}')

    assert module.read_spec(spec_path)["kind"] == "bar"


@pytest.mark.skipif(not _has_matplotlib(), reason="matplotlib 只在镜像（CHARTS=on）或可选依赖里")
def test_render_writes_png(tmp_path):
    module = _load_script()
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(_spec(), ensure_ascii=False), encoding="utf-8")
    output = tmp_path / "chart.png"

    written = module.render(module.read_spec(spec_path), output)

    assert written.is_file()
    assert written.stat().st_size > 1024


# ---------------------------------------------------------------------------
# Graphviz 示意图
# ---------------------------------------------------------------------------

DIAGRAM_SCRIPT = REPO_ROOT / "docker" / "executor-office" / "charts" / "render_diagram.py"


def _load_diagram_script():
    spec = importlib.util.spec_from_file_location("render_diagram_script", DIAGRAM_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_diagram_script_path_is_consistent_across_skill_dockerfile_and_code():
    skill_text = render_skill_paths(SKILL.read_text(encoding="utf-8"))
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")

    assert DIAGRAM_SCRIPT.is_file()
    assert office_charts.DIAGRAM_RENDER_SCRIPT in skill_text
    assert office_charts.DIAGRAM_RENDER_SCRIPT in dockerfile
    assert "docker/executor-office/charts/render_diagram.py" in dockerfile
    assert "graphviz" in dockerfile


def test_diagram_check_reports_missing_graphviz(monkeypatch, capsys):
    module = _load_diagram_script()
    monkeypatch.setattr(module.shutil, "which", lambda _name: None)

    assert module.main(["--check"]) == 1
    assert "graphviz" in capsys.readouterr().err


ADD_CHART_SCRIPT = REPO_ROOT / "docker" / "executor-office" / "charts" / "add_chart_slide.py"


def _load_add_chart_script():
    spec = importlib.util.spec_from_file_location("add_chart_slide_script", ADD_CHART_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_add_chart_slide_script_path_is_consistent():
    skill_text = render_skill_paths(SKILL.read_text(encoding="utf-8"))
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    assert ADD_CHART_SCRIPT.is_file()
    assert office_charts.ADD_CHART_SLIDE_SCRIPT in skill_text
    assert office_charts.ADD_CHART_SLIDE_SCRIPT in dockerfile
    assert "docker/executor-office/charts/add_chart_slide.py" in dockerfile


def test_add_chart_slide_creates_a_native_chart(tmp_path):
    pytest.importorskip("pptx", reason="python-pptx 只在镜像 / 可选依赖里")
    deck_path = tmp_path / "deck.pptx"
    Presentation().save(deck_path)
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(
        json.dumps(
            {
                "kind": "bar",
                "columns": ["月份", "营收", "成本"],
                "rows": [["1月", 120, 80], ["2月", 150, 96]],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    output = tmp_path / "out.pptx"
    assert _load_add_chart_script().main([str(deck_path), str(spec_path), str(output), "--title", "营收趋势"]) == 0
    deck = Presentation(output)
    assert len(deck.slides) == 1
    assert any(getattr(shape, "has_chart", False) for shape in deck.slides[0].shapes)
    assert deck.slides[0].shapes.title.text == "营收趋势"


ADD_PICTURE_SCRIPT = REPO_ROOT / "docker" / "executor-office" / "charts" / "add_picture_slide.py"


def _load_add_picture_script():
    spec = importlib.util.spec_from_file_location("add_picture_slide_script", ADD_PICTURE_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_add_picture_slide_script_path_is_consistent():
    skill_text = render_skill_paths(SKILL.read_text(encoding="utf-8"))
    dockerfile = DOCKERFILE.read_text(encoding="utf-8")
    assert ADD_PICTURE_SCRIPT.is_file()
    assert office_charts.ADD_PICTURE_SLIDE_SCRIPT in skill_text
    assert office_charts.ADD_PICTURE_SLIDE_SCRIPT in dockerfile
    assert "docker/executor-office/charts/add_picture_slide.py" in dockerfile


def test_add_picture_slide_creates_a_picture_slide(tmp_path):
    pytest.importorskip("pptx", reason="python-pptx 只在镜像 / 可选依赖里")
    deck_path = tmp_path / "deck.pptx"
    Presentation().save(deck_path)
    image_path = tmp_path / "chart.png"
    Image.new("RGB", (32, 18), (10, 20, 30)).save(image_path)
    output = tmp_path / "out.pptx"
    assert (
        _load_add_picture_script().main(
            [
                str(deck_path),
                str(image_path),
                str(output),
                "--title",
                "图片图表",
                "--caption",
                "结论一句话",
            ]
        )
        == 0
    )
    deck = Presentation(output)
    assert len(deck.slides) == 1
    assert any(getattr(shape, "shape_type", None) == 13 for shape in deck.slides[0].shapes)
    assert deck.slides[0].shapes.title.text == "图片图表"
