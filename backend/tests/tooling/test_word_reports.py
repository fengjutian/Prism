import shutil
from io import BytesIO

import pytest
from docx import Document
from docx.shared import Inches, Pt, RGBColor
from prism_tools.engines.pro import pro_documents, word_quality, word_reports
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.entities import ToolDefinition
from app.services.agents.catalog import agent_templates
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.office.local import local_catalog, local_files


def dump(doc):
    buffer = BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def test_report_outline_progress_and_legacy_resume():
    _, body, progress = pro_documents.word("create_report", {"title": "Review", "report_type": "official"}, [])
    assert progress["pending"] == [1, 2, 3, 4]
    doc = Document(BytesIO(body))
    assert not any("{{chapter_" in p.text for p in doc.paragraphs)
    marker = next(p for p in doc.paragraphs if p.text == "待填写")
    marker.style = "Normal"
    marker.text = "{{chapter_1}}"
    body = dump(doc)
    for number in range(1, 5):
        _, body, progress = pro_documents.word(
            "write_chapter",
            {"chapter_number": number, "chapter_title": str(number), "chapter_body": "Body"},
            [body],
        )
        assert progress["pending"] == list(range(number + 1, 5))
    assert progress["delivery_status"] == "review"
    assert pro_documents.word("report_status", {}, [body])["pending"] == []


def create(kind="research"):
    return local_files.process("word.create_report", {"report_type": kind, "title": "Quarterly review"}, None)[1]


def write(data, n, text):
    return pro_documents.word(
        "write_chapter", {"chapter_number": n, "chapter_title": f"Section {n}", "chapter_body": text}, [data]
    )[1]


@pytest.mark.parametrize("kind", ["official", "technical", "bid", "contract", "research"])
def test_templates_and_checkpoint(kind):
    data = create(kind)
    status = pro_documents.word("report_status", {}, [data])
    assert status["titles"] == list(word_reports.TEMPLATES[kind][3])
    first = write(data, 1, "Cost: 12\n## Evaluation\nPlan A")
    assert pro_documents.word("report_status", {}, [first])["next_number"] == 2
    second = write(first, 2, "Cost: 14\n### Skipped")
    result = pro_documents.word("report_status", {}, [second])
    assert result["next_number"] == 3 and result["metric_conflicts"][0]["label"] == "Cost"
    assert result["heading_gaps"] == ["Skipped"]
    with pytest.raises(ValueError):
        write(second, 1, "Overwrite")


def test_hundred_pages_resume():
    doc = Document()
    for n in range(1, 101):
        doc.add_heading(f"Section {n}", 1).paragraph_format.page_break_before = n > 1
        doc.add_paragraph(f"Content {n}")
    data = write(dump(doc), 101, "Final section")
    result = pro_documents.word("report_status", {}, [data])
    assert result["chapter_count"] == 101 and result["previous_tail"] == "Final section"
    assert not result["pending"]
    if shutil.which("soffice") and word_quality.advanced_media.pymupdf:
        assert pro_documents.word("layout_check", {}, [data])["page_count"] >= 100


def test_reference_and_direct_formatting(tmp_path):
    ref = Document()
    ref.styles["Heading 1"].font.color.rgb = RGBColor.from_string("482349")
    p = ref.add_paragraph()
    p.paragraph_format.space_after = Pt(17)
    run = p.add_run("PRIVATE SAMPLE")
    run.font.name = "Georgia"
    run.font.size = Pt(14)
    baseline = tmp_path / "reference.docx"
    baseline.write_bytes(dump(ref))
    target = tmp_path / "draft.docx"
    target.write_bytes(create())
    _, data, _ = local_files.process(
        "word.reference_style",
        {"path": target.name, "baseline": baseline.name},
        None,
        sources={target.name: target, baseline.name: baseline},
    )
    out = Document(BytesIO(data))
    assert out.styles["Normal"].font.name == "Georgia"
    assert out.styles["Normal"].font.size.pt == 14
    assert out.styles["Normal"].paragraph_format.space_after.pt == 17
    assert str(out.styles["Heading 1"].font.color.rgb) == "482349"
    assert out.paragraphs[0].text == "Quarterly review"
    assert all("PRIVATE SAMPLE" not in p.text for p in out.paragraphs)


@pytest.mark.skipif(not shutil.which("soffice") or not word_quality.advanced_media.pymupdf, reason="No renderer")
def test_repair_and_rerender():
    doc = Document()
    doc.add_heading("Heading", 1)
    table = doc.add_table(rows=1, cols=2)
    for column in table.columns:
        column.width = Inches(6)
        column.cells[0].text = "Values"
    _, data, report = pro_documents.word("finalize", {}, [dump(doc)])
    assert report["accepted"] and report["attempted"]["tables"] == 1
    assert report["before"]["page_count"] and report["after"]["page_count"]
    assert Document(BytesIO(data)).tables[0].columns[0].width < Inches(6)


def test_repair_rollback(monkeypatch):
    original = create()
    scans = iter(
        [
            {"flagged_pages": 0, "findings": [], "truncated": False},
            {"flagged_pages": 1, "findings": [{"issues": ["blank_page"]}], "truncated": False},
        ]
    )
    monkeypatch.setattr(word_quality, "publish", lambda *_: next(scans))
    _, data, report = pro_documents.word("finalize", {}, [original])
    assert not report["accepted"] and data == original


def test_writer_tools(client):
    agent = next(t for t in agent_templates.default_templates(locale="zh") if t.slug == "document-writer")
    assert {"agent_list", "spawn_subagent", "spawn_subagents", "word.picture"} <= set(agent.expert.tools)
    with SessionLocal() as db:
        local_catalog.register(db)
        for name, options in {
            "create_report": {"report_type": "bid", "title": "Proposal"},
            "reference_style": {"artifact_id": "target", "baseline_artifact_id": "sample"},
            "write_chapter": {
                "artifact_id": "target",
                "chapter_title": "Test",
                "chapter_number": 1,
                "chapter_body": "Intro",
            },
            "report_status": {"artifact_id": "target"},
            "finalize": {"artifact_id": "target"},
        }.items():
            tool = db.scalar(select(ToolDefinition).filter_by(name="word." + name))
            assert tool.name in agent.expert.tools
            ToolRegistry.validate_arguments(tool, options)
