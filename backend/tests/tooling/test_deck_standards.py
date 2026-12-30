from io import BytesIO

import pytest
from pptx import Presentation
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.entities import ToolDefinition
from app.services.tooling.core.registry import ToolRegistry
from app.services.tooling.office.deck import deck_intent, deck_ir, deck_pipeline, deck_standards, deck_studio
from app.services.tooling.office.local import local_catalog


def sample():
    args = {
        "title": "团队培训",
        "scenario": "enterprise_training",
        "duration_minutes": 30,
        "slides": [
            {"title": "业务培训", "type": "cover", "text": "第一个案例"},
            {
                "title": "季度营收",
                "type": "data_insight",
                "message": "三季度增长",
                "unit": "万元",
                "emphasis": "Q3",
                "data": [{"季度": "Q1", "营收": 80}, {"季度": "Q2", "营收": 92}, {"季度": "Q3", "营收": 105}],
            },
            {
                "title": "销售表格",
                "type": "table",
                "table": {
                    "columns": ["商品", "数量"],
                    "rows": [["商品" + str(i), i] for i in range(17)],
                    "highlight_rows": [10],
                },
            },
        ]
        + [{"title": k, "type": k, "text": "申请\n批准\n驳回"} for k in deck_ir.COMPONENTS[:-1]],
    }
    return args


def test_enterprise_contract(client):
    with SessionLocal() as db:
        local_catalog.register(db)
        tool = db.scalar(select(ToolDefinition).filter_by(name="ppt.create_deck"))
        normalized = deck_studio.normalize_diagrams(sample())
        ToolRegistry.validate_arguments(tool, normalized)
        assert not deck_intent.preflight(normalized["slides"])
        assert deck_studio.normalize_diagrams(normalized) == normalized


def test_native_objects_and_timing():
    args = sample()
    plan = deck_pipeline.structured_slides(args)
    assert sum(plan["visual_plan"]["seconds"]) == 1800
    parts = [s["table"] for s in plan["slides"] if "table" in s]
    assert len(parts) > 1
    assert [row[1] for part in parts for row in part["rows"]] == list(range(17))
    assert [part["rows"][i - 1][1] for part in parts for i in part["highlight_rows"]] == [9]
    _, body = deck_pipeline.run("ppt.create_deck", args, None)
    deck = Presentation(BytesIO(body))
    assert len(deck.slides) == len(plan["slides"])
    chart = next(s.chart for s in deck.slides[1].shapes if s.has_chart)
    assert "万元" in chart.plots[0].data_labels.number_format
    points = chart.series[0].points
    assert points[0].format.fill.fore_color.rgb != points[2].format.fill.fore_color.rgb
    tables = [s.table for slide in deck.slides for s in slide.shapes if s.has_table]
    assert len(tables) == len(parts)
    assert all(t.cell(0, 0).text == "商品" for t in tables)
    assert any(s.name == "Page number" for s in deck.slides[-1].shapes)
    assert deck_standards.width_em("WWW", "Arial") > deck_standards.width_em("iii", "Arial")


def test_native_table_limits():
    args = sample()
    args["auto_split"] = False
    with pytest.raises(ValueError):
        deck_pipeline.run("ppt.create_deck", args, None)
    assert deck_intent.preflight([{"table": {"columns": ["A", "B"], "rows": [[1, 2, 3]]}}])
    assert len(deck_ir.TYPES) >= 40
    for scenario in deck_ir.TEMPLATES:
        plan = deck_pipeline.structured_slides({"scenario": scenario, "slides": [{"title": "A", "text": "B"}]})
        assert plan["visual_plan"]["standards"]["page_numbers"]
