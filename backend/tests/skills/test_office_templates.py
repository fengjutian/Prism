"""Office 模板资产：构建脚本、产物语义、与被引用路径的一致性。

模板不进仓库（二进制黑盒），由 `docker/executor-office/templates/build_templates.py`
在构建镜像时生成。所以这里测的是**生成器**，不是"某份文件长什么样"：

1. 生成出来的 docx / pptx 能重新打开，样式与结构符合技能正文的承诺；
2. 路径常量在「构建脚本 / 后端常量 / 技能正文 / Dockerfile」四处一致；
3. 母版缩放到 16:9 之后占位符真的跟着走了（不是只改了 slide_width）。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from app.services.tooling.office import templates as office_templates

REPO_ROOT = Path(__file__).resolve().parents[3]
BUILDER = REPO_ROOT / "docker" / "executor-office" / "templates" / "build_templates.py"
DOCKERFILE = REPO_ROOT / "docker" / "executor-office" / "Dockerfile"
SKILLS_ROOT = REPO_ROOT / "backend" / "app" / "builtin_skills"


def _load_builder():
    spec = importlib.util.spec_from_file_location("office_template_builder", BUILDER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    """生成一次，整模块复用（生成 5 份文件，没必要每个用例重跑）。

    pptx 只在执行器镜像 / 可选依赖里，本机没有就只建 docx——相应用例自己会 skip。
    """
    out = tmp_path_factory.mktemp("templates")
    builder = _load_builder()
    for template_id in office_templates.DOCX_TEMPLATE_FILES:
        builder.build_docx(template_id, out / "docx" / f"{template_id}.docx")
    if importlib.util.find_spec("pptx") is not None:
        for template_id in office_templates.PPTX_TEMPLATE_FILES:
            builder.build_pptx(template_id, out / "pptx" / f"{template_id}.pptx")
    return out


# ---------------------------------------------------------------------------
# 路径一致性：四处必须说同一件事
# ---------------------------------------------------------------------------


def test_builder_and_backend_agree_on_template_root():
    assert _load_builder().TEMPLATES_ROOT == office_templates.OFFICE_TEMPLATES_ROOT


def test_skill_texts_reference_every_template_path():
    document_text = (SKILLS_ROOT / "document-authoring" / "SKILL.md").read_text(encoding="utf-8")
    deck_text = (SKILLS_ROOT / "deck-authoring" / "SKILL.md").read_text(encoding="utf-8")

    for path in office_templates.docx_template_paths().values():
        assert path in document_text, f"文档技能正文缺少模板路径 {path}"
    for path in office_templates.pptx_template_paths().values():
        assert path in deck_text, f"PPT 技能正文缺少母版路径 {path}"


def test_dockerfile_builds_templates_at_image_build_time():
    text = DOCKERFILE.read_text(encoding="utf-8")
    # 脚本进镜像
    assert "docker/executor-office/templates/build_templates.py" in text
    assert office_templates.TEMPLATE_BUILDER_SCRIPT in text
    # 构建时就生成，而不是等第一次调用
    assert "RUN python3" in text and "--out" in text
    assert office_templates.OFFICE_TEMPLATES_ROOT in text


# ---------------------------------------------------------------------------
# Word 产物
# ---------------------------------------------------------------------------


def test_every_docx_template_reopens_with_expected_styles(built):
    from docx import Document

    for template_id in office_templates.DOCX_TEMPLATE_FILES:
        path = built / "docx" / f"{template_id}.docx"
        assert path.is_file(), template_id
        doc = Document(str(path))  # 打不开就是交付失败，这里直接断言

        normal = doc.styles["Normal"]
        assert normal.font.size.pt == pytest.approx(10.5)
        assert doc.styles["Heading 1"].font.size.pt == pytest.approx(18)
        assert doc.styles["Heading 2"].font.size.pt == pytest.approx(14)
        assert doc.styles["Body Text"].font.size.pt == pytest.approx(10.5)


def test_chinese_font_is_set_on_east_asian_attribute(built):
    """`font.name` 只写西文；中文必须落在 w:eastAsia 上，否则会静默回落。"""
    from docx import Document
    from docx.oxml.ns import qn

    doc = Document(str(built / "docx" / "report.docx"))
    rpr = doc.styles["Heading 1"].element.find(qn("w:rPr"))
    rfonts = rpr.find(qn("w:rFonts"))
    assert rfonts.get(qn("w:eastAsia")) == "Noto Sans CJK SC"


def test_report_and_proposal_have_cover_placeholders(built):
    from docx import Document

    for template_id in ("report", "proposal"):
        doc = Document(str(built / "docx" / f"{template_id}.docx"))
        text = "\n".join(p.text for p in doc.paragraphs)
        assert "{{title}}" in text
        assert "{{subtitle}}" in text
        assert "{{owner}}" in text
        assert "{{date}}" in text


def test_header_and_footer_placeholders(built):
    from docx import Document
    from docx.oxml.ns import qn

    doc = Document(str(built / "docx" / "report.docx"))
    section = doc.sections[0]
    assert "{{header}}" in section.header.paragraphs[0].text

    footer_xml = section.footer.paragraphs[0]._p.xml
    # 页码是 PAGE 域，不是写死的"第 1 页"
    assert "PAGE" in footer_xml
    assert qn("w:instrText") is not None


def test_weekly_has_the_four_ready_made_sections(built):
    from docx import Document

    doc = Document(str(built / "docx" / "weekly.docx"))
    headings = [p.text for p in doc.paragraphs if p.style.name == "Heading 1"]
    assert headings == ["本周完成", "关键数据", "问题与风险", "下周计划"]


def test_minutes_ships_a_todo_table_with_header_row(built):
    from docx import Document

    doc = Document(str(built / "docx" / "minutes.docx"))
    headings = [p.text for p in doc.paragraphs if p.style.name == "Heading 1"]
    assert headings == ["议题", "结论", "待办", "下次议程"]

    assert len(doc.tables) == 1
    header_cells = [cell.text for cell in doc.tables[0].rows[0].cells]
    assert header_cells == ["事项", "责任人", "截止时间"]


# ---------------------------------------------------------------------------
# PowerPoint 母版
# ---------------------------------------------------------------------------


def test_pptx_master_is_16x9_with_allowed_layouts(built):
    pptx = pytest.importorskip("pptx", reason="python-pptx 只在执行器镜像 / 可选依赖里")
    from pptx.util import Inches

    deck = pptx.Presentation(str(built / "pptx" / "corp-16x9.pptx"))
    assert deck.slide_width == Inches(13.333)
    assert deck.slide_height == Inches(7.5)

    names = [layout.name for layout in deck.slide_layouts]
    # 技能正文写死的四个版式索引，母版里必须真是这些名字
    assert names[0] == "Title Slide"
    assert names[1] == "Title and Content"
    assert names[2] == "Section Header"
    assert names[5] == "Title Only"
    assert names[6] == "Blank"


def test_pptx_layout_placeholders_are_scaled_not_left_at_4x3(built):
    """只改 slide_width 会让占位符停在 10 英寸版面上——这里挡住那种实现。"""
    pptx = pytest.importorskip("pptx", reason="python-pptx 只在执行器镜像 / 可选依赖里")
    from pptx.util import Inches

    deck = pptx.Presentation(str(built / "pptx" / "corp-16x9.pptx"))
    content = deck.slide_layouts[1]
    widest = max(shape.width for shape in content.placeholders if shape.width)
    # 13.333 英寸版面上，正文占位符要明显宽于 4:3 时的 9 英寸
    assert widest > Inches(9.5)


def test_pptx_theme_carries_cjk_font(built):
    pptx = pytest.importorskip("pptx", reason="python-pptx 只在执行器镜像 / 可选依赖里")
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT

    deck = pptx.Presentation(str(built / "pptx" / "corp-16x9.pptx"))
    theme = deck.slide_masters[0].part.part_related_by(RT.THEME)
    xml = theme.blob.decode("utf-8")
    assert "Noto Sans CJK SC" in xml
    assert "1F4E79" in xml
