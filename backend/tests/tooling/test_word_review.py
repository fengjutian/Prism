import shutil
from io import BytesIO

import pytest
from docx import Document
from docx.shared import Inches
from PIL import Image
from prism_tools.engines.local import local_office
from prism_tools.engines.pro import word_quality, word_reports, word_review


def test_chart_recommendations_and_delivery_scores():
    doc = Document()
    clean = {"page_count": 1, "flagged_pages": 0, "findings": [], "truncated": False}
    empty = word_review.quality_score(word_review.review_document(doc), clean)
    assert empty["score"] == sum(empty["components"].values()) == 0
    doc.add_heading("Workflow", 1)
    table = doc.add_table(rows=3, cols=2)
    for row, values in zip(table.rows, [("Period", "Rate"), ("Q1", "15%"), ("Q2", "17%")], strict=True):
        for cell, value in zip(row.cells, values, strict=True):
            cell.text = value
    picture, chart = word_reports._status(doc)["illustration_plan"]
    assert picture["needs_asset"] and chart["tool"] == "word.line_chart"
    assert chart["amounts"] == [15, 17] and chart["title"] == "Rate (%)"
    table.cell(2, 1).text = "0.17"
    assert word_review.illustrations(doc) == [picture]
    review = word_review.review_document(doc)
    assert (
        word_review.quality_score(review, clean)["score"]
        > word_review.quality_score(review, dict(clean, flagged_pages=1))["score"]
    )
    assert not word_reports._no_regression(clean, dict(clean, page_count=2))
    flagged = dict(clean, page_count=5, flagged_pages=1, findings=[{"page": 1, "issues": ["near_page_edge"]}])
    assert not word_reports._no_regression(flagged, dict(flagged, page_count=2))
    assert word_reports._no_regression(flagged, clean)


def test_document_review():
    doc = Document()
    doc.add_heading("Overview", 1)
    doc.add_paragraph("{{chapter_1}}")
    doc.add_heading("Results", 1)
    text = "季度转化率增长了12%，上线范围包括客服和财务部门，数据统计截至十二月最后一个工作日。"
    doc.add_paragraph(text)
    doc.add_paragraph(text)
    doc.add_heading("Appendix", 1)
    table = doc.add_table(1, 2)
    table.cell(0, 0).text = "43%"
    table.cell(0, 1).text = "来源：销售台账"
    report = word_reports._status(doc)["content_review"]
    assert report["body_coverage_percent"] == 66.7
    assert report["issue_counts"] == {
        "unfilled_placeholder": 1,
        "empty_chapter": 1,
        "check_numeric_source": 1,
        "repeated_paragraph": 1,
    }
    duplicate = next(row for row in report["findings"] if row["issue"] == "repeated_paragraph")
    assert duplicate == {"issue": "repeated_paragraph", "chapter": 2, "block": 5, "first_block": 4}


def test_bounded_review():
    doc = Document()
    for _ in range(60):
        doc.add_paragraph("TODO")
    report = word_review.review_document(doc)
    assert report["truncated"] and len(report["findings"]) == 50
    assert report["issue_counts"]["draft_marker"] == 60
    assert report["body_coverage_percent"] is None


def tall_picture():
    stream = BytesIO()
    Image.new("RGB", (60, 300), "navy").save(stream, "PNG")
    doc = Document()
    doc.add_picture(stream, height=Inches(12))
    return local_office._save(doc, "docx")[1]


@pytest.mark.parametrize("regress", [True, False])
def test_second_pass_retains_best_version(monkeypatch, regress):
    body = tall_picture()
    clean = {"page_count": 1, "flagged_pages": 0, "findings": [], "truncated": False}
    bad = dict(clean, flagged_pages=1, findings=[{"page": 1, "issues": ["near_page_edge"]}])
    scans = iter([clean, clean, bad if regress else clean])
    monkeypatch.setattr(word_quality, "publish", lambda *_: next(scans))
    _, result, report = word_reports.process("finalize", {}, [body])
    assert report["rounds"][1]["accepted"] == (not regress)
    assert report["delivered"] == clean
    shape = Document(BytesIO(result)).inline_shapes[0]
    assert (shape.height.inches == 12) == regress
    assert shape.height == pytest.approx(5 * shape.width, abs=5)


@pytest.mark.skipif(not shutil.which("soffice") or not word_quality.advanced_media.pymupdf, reason="No renderer")
def test_render_tall_picture():
    _, result, report = word_reports.process("finalize", {}, [tall_picture()])
    assert report["rounds"][-1]["accepted"]
    assert Document(BytesIO(result)).inline_shapes[0].height.inches < 9
    assert report["delivered"]["flagged_pages"] == 0
