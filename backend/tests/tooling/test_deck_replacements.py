import io

import pytest
from pptx import Presentation

from app.services.tooling.office.deck import deck_pipeline


def test_edit_one_native_block_and_keep_style():
    spec = {
        "title": "Decision",
        "text": "",
        "design": "comparison",
        "blocks": [{"heading": "Before", "body": "Draft"}, {"heading": "After", "body": "Review"}],
    }
    _, data = deck_pipeline.run("ppt.create_deck", {"slides": [spec]}, None)

    def replace(original):
        return deck_pipeline.run(
            "ppt.regenerate_slide",
            {"page": 1, "path": "a.pptx", "replacements": [{"original": original, "replacement": "Final"}]},
            lambda _: data,
        )[1]

    result = Presentation(io.BytesIO(replace("After")))
    shapes = {s.text: s for s in result.slides[0].shapes}
    assert set(shapes) == {"Decision", "Before", "Final", "Draft", "Review"}
    assert shapes["Final"].text_frame.paragraphs[0].font.bold
    with pytest.raises(ValueError):
        replace("wrong")
