import shutil
from io import BytesIO
from zipfile import ZipFile

import pytest
from docx import Document
from openpyxl import load_workbook
from prism_tools.engines.advanced import advanced_office
from prism_tools.engines.local import local_office
from prism_tools.engines.pro import pro_documents, word_quality


def source():
    return local_office.word("create", {"title": "Report", "text": "Before\n{{chart}}\nAfter"}, None)[1]


def chart(kind="add_chart", data=None):
    return pro_documents.word(
        kind, {"title": "Revenue", "labels": ["Jan", "Feb"], "amounts": [3, 7]}, [data or source()]
    )[1]


@pytest.mark.parametrize(
    ("op", "tag"), [("add_chart", "barChart"), ("line_chart", "lineChart"), ("pie_chart", "pieChart")]
)
def test_word_studio(op, tag):
    data = chart(op)
    doc = Document(BytesIO(data))
    assert len(doc.inline_shapes) == 1
    assert [p.text for p in doc.paragraphs] == ["Report", "Before", "", "Revenue", "After"]
    with ZipFile(BytesIO(data)) as z:
        assert tag.encode() in z.read("word/charts/prism1.xml")
        ws = load_workbook(BytesIO(z.read("word/embeddings/PrismData1.xlsx"))).active
        assert list(ws.values) == [(None, "Revenue"), ("Jan", 3), ("Feb", 7)]
    preview = advanced_office._chart_preview(data)
    with ZipFile(BytesIO(preview)) as z:
        assert not any("embeddings/" in name for name in z.namelist())
        assert b"externalData" not in z.read("word/charts/prism1.xml")
    assert len(Document(BytesIO(chart(data=data))).inline_shapes) == 2


def test_guarded_edit():
    doc = Document()
    p = doc.add_paragraph()
    p.add_run("First half").bold = True
    p.add_run(" and last").italic = True
    for _ in range(100):
        doc.add_paragraph("example")
    body = local_office._save(doc, "docx")[1]
    page = pro_documents.word("review_context", {"index": 81}, [body])
    assert page["next_index"] == 101
    args = {"index": 1, "old": "half and", "new": "part"}
    output = pro_documents.word("edit_paragraph", args, [body])[1]
    p = Document(BytesIO(output)).paragraphs[0]
    assert p.text == "First part last" and p.runs[0].bold and p.runs[1].italic
    with pytest.raises(ValueError):
        pro_documents.word("edit_paragraph", args, [output])
    with pytest.raises(ValueError):
        pro_documents.word("edit_paragraph", dict(args, index=3, old="a"), [chart()])


def test_design():
    body = local_office.word(
        "create", {"title": "Demo", "text": "| Name | Value |\n| --- | --- |\n| A | 5 |"}, None
    )[1]
    out = pro_documents.word("design", {"theme": "green", "family": "Arial", "points": 12, "margin": 20}, [body])[
        1
    ]
    doc = Document(BytesIO(out))
    assert str(doc.styles["Title"].font.color.rgb) == "14604D"
    assert doc.tables[0].cell(0, 0)._tc.xpath("./w:tcPr/w:shd/@w:fill") == ["14604D"]


def test_invalid_chart():
    for values in [[-1, 2], [0, 0], [1]]:
        with pytest.raises(ValueError):
            pro_documents.word(
                "pie_chart", {"labels": ["A", "B"], "amounts": values, "title": "Chart"}, [source()]
            )


@pytest.mark.skipif(not shutil.which("soffice") or not word_quality.advanced_media.pymupdf, reason="No renderer")
def test_render_chart():
    body = chart()
    pdf = word_quality.publish("export_pdf", {}, body)[1]
    with word_quality.advanced_media.pymupdf.open(stream=pdf, filetype="pdf") as pages:
        assert "Jan" in pages[0].get_text() and "Feb" in pages[0].get_text()
        assert pages[0].get_drawings()
