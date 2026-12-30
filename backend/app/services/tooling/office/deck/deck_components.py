"""Editable business scenarios and branching diagrams."""

from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Pt

from app.services.tooling.office.deck import deck_design, deck_standards


def render(deck, slide, spec, args):
    kind = spec["type"]
    rules = deck_standards.rules(args)
    bg, ink, accent = deck_design.palette({"theme": args.get("theme", "business"), **args.get("brand", {})})
    parts = [(block.get("heading", ""), block["body"]) for block in spec.get("blocks", [])]
    if not parts:
        parts = [("", line) for line in spec["text"].splitlines() if line.strip()]
    if not 1 <= len(parts) <= 6:
        raise ValueError
    placeholder = slide.placeholders[1]._element
    placeholder.getparent().remove(placeholder)
    margin = rules.margin
    width = 1 - 2 * margin

    def write(box, text, role, *, fill=None, shape=None, size=None, bold=False, center=False):
        bounds = deck_design.rect(deck, box)
        obj = slide.shapes.add_shape(shape, *bounds) if shape else slide.shapes.add_textbox(*bounds)
        obj.name = role
        if fill:
            obj.fill.solid()
            obj.fill.fore_color.rgb = fill
            obj.line.fill.background()
        frame = obj.text_frame
        frame.word_wrap = True
        frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
        frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        frame.margin_top = frame.margin_bottom = Pt(1)
        frame.margin_left = frame.margin_right = Pt(6)
        frame.text = text
        for p in frame.paragraphs:
            p.font.name = rules.font
            p.font.bold = bold
            p.font.color.rgb = bg if fill else accent if bold else ink
            p.font.size = Pt(size or rules.body_pt)
            if center:
                p.alignment = PP_ALIGN.CENTER
        return obj

    def link(x, y, u, v):
        line = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, *deck_design.rect(deck, (x, y, u, v)))
        line.line.color.rgb = accent
        line.line.width = Pt(1.8)
        arrow = OxmlElement("a:tailEnd")
        arrow.set("type", "triangle")
        line.line._get_or_add_ln().append(arrow)

    total = len(parts)
    labels = ["\n".join(filter(None, (a, b))) for a, b in parts]
    if kind in ("decision", "org_chart"):
        if total < 2 or (kind == "decision" and total != 3):
            raise ValueError
        if kind == "decision":
            write((0.30, 0.21, 0.40, 0.31), labels[0], "Decision", shape=MSO_SHAPE.DIAMOND, fill=ink, center=True)
        else:
            write((0.28, 0.24, 0.44, 0.17), labels[0], "Parent", fill=ink, center=True)
        for i, box in enumerate(rules.grid(total - 1, total - 1, 0.66, 0.86)):
            x, y, w, _ = box
            link(0.5, 0.52 if kind == "decision" else 0.41, x + w / 2, y)
            write(box, labels[i + 1], "Branch", fill=accent, center=True)
        return
    if kind == "kpi":
        for (heading, value), (x, y, w, h) in zip(
            parts, rules.grid(total, min(total, 3), 0.27, 0.85), strict=True
        ):
            write((x, y, w, h * 0.6), value, "KPI value", size=38, bold=True, center=True)
            if heading:
                write((x, y + h * 0.62, w, h * 0.36), heading, "KPI label", center=True)
        return
    top = 0.23
    if spec.get("blocks") and spec["text"]:
        write((margin, 0.21, width, 0.1), spec["text"], "Introduction", bold=True)
        top = 0.34
    for i, ((heading, body), (x, y, w, h)) in enumerate(zip(parts, rules.grid(total, 1, top), strict=True)):
        if kind == "chat":
            write(
                (x + (w * 0.2 if i % 2 else 0), y, w * 0.8, h),
                ("  ".join(filter(None, (heading, body)))),
                "Message",
                fill=accent if i % 2 else ink,
            )
        elif kind == "email" and i == 0:
            write((x, y, w, h), labels[i], "Subject", bold=True, fill=ink)
        elif kind == "approval":
            write((x, y, 0.07, h), str(i + 1), "Stage", fill=accent, center=True)
            write((x + 0.09, y, w - 0.09, h), "   ".join(filter(None, (heading, body))), "Approval")
        elif kind == "swimlane":
            write((x, y, w * 0.22, h), heading or str(i + 1), "Owner", fill=ink, center=True)
            left = x + w * (0.25 + 0.32 * i / max(1, total - 1))
            write((left, y, w * 0.42, h), body, "Activity", shape=MSO_SHAPE.CHEVRON, fill=accent, center=True)
        elif heading:
            label = 0.30 if kind == "report" else 0.24
            write((x, y, w * label, h), heading, "Field", bold=True, fill=ink if kind == "ticket" else None)
            write((x + w * (label + 0.02), y, w * (0.98 - label), h), body, "Detail")
        else:
            write((x, y, w, h), body, "Detail", bold=i == 0)
