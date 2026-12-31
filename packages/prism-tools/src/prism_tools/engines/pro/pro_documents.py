import csv
import io

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt
from pptx import Presentation
from pptx.chart.data import ChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Mm as SlideMm

from prism_tools.engines.advanced import advanced_office
from prism_tools.engines.deck import slide_design
from prism_tools.engines.local import local_office, local_zip
from prism_tools.engines.pro import word_front, word_quality, word_reports, word_studio


def _field(p, code):
    field = OxmlElement("w:fldSimple")
    field.set(qn("w:instr"), code)
    field.set(qn("w:dirty"), "true")
    p._p.append(field)


def word(op, a, data):
    if op in {"create_report", "reference_style", "write_chapter", "report_status", "finalize"}:
        return word_reports.process(op, a, data)
    if op in {"render", "preview", "layout_check", "export_pdf"}:
        return word_quality.publish(op, a, data[0])
    doc = Document(local_office._source(data[0]))
    if op == "review_context":
        return word_studio.context(doc, a["index"])
    if op == "edit_paragraph":
        word_studio.edit(doc, a)
        return local_office._save(doc, "docx")
    if op in word_studio.CHARTS:
        word_studio.add_chart(doc, op, a)
        return local_office._save(doc, "docx")
    if op in {"apply_theme", "design"}:
        word_quality.apply_theme(doc, a)
        if op == "design":
            word_studio.design(doc, doc.styles["Heading 1"].font.color.rgb)
        return local_office._save(doc, "docx")
    if op == "track_changes":
        word_quality.revise(doc, a["old"], a["new"])
        return local_office._save(doc, "docx")
    paragraphs = doc.paragraphs
    if op == "statistics":
        return {
            "paragraphs": len(paragraphs),
            "characters": sum(len(p.text) for p in paragraphs),
            "words": sum(len(p.text.split()) for p in paragraphs),
            "tables": len(doc.tables),
        }
    if op == "comments":
        return {
            "comments": [
                {
                    "author": comment.author,
                    "initials": comment.initials,
                    "comment_id": comment.comment_id,
                    "timestamp": comment.timestamp.isoformat() if comment.timestamp else None,
                    "text": comment.text[:500],
                }
                for comment in list(doc.comments)[:100]
            ]
        }
    if op == "links":
        return {"links": [link.url[:500] for p in paragraphs for link in p.hyperlinks][:100]}
    if op == "table_csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        for row in doc.tables[a["index"] - 1].rows:
            writer.writerow(
                ["'" + c.text if c.text.lstrip().startswith(("=", "+", "-", "@")) else c.text for c in row.cells]
            )
            if buf.tell() > 16000000:
                raise ValueError
        return "csv", buf.getvalue().encode("utf-8-sig")
    if op == "mail_merge":
        files = {}
        for i, mapping in enumerate(a["records"], 1):
            files[f"letter-{i}.docx"] = advanced_office.word("template", {"replacements": mapping}, data)[1]
            if sum(map(len, files.values())) > 32 * 1024**2:
                raise ValueError
        return "zip", local_zip._pack(files)[0][1]
    if op == "toc":
        if word_front.has_toc(doc):
            return "docx", data[0]
        _field(
            paragraphs[0].insert_paragraph_before() if paragraphs else doc.add_paragraph(),
            r'TOC \o "1-3" \h \z \u',
        )
    elif op == "style":
        font = doc.styles["Normal"].font
        font.name = a["family"]
        font.size = Pt(a["points"])
        font._element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), a["family"])
    elif op == "page_break":
        doc.add_page_break()
        doc.add_paragraph(a["text"])
    elif op == "comment":
        p = next(p for p in paragraphs if a["old"] in p.text and p.runs)
        doc.add_comment(p.runs, text=a["text"], author="Prism")
    elif op == "page_numbers":
        seen = set()
        for section in doc.sections:
            p = section.footer.paragraphs[0]
            if p._p not in seen:
                _field(p, "PAGE")
                seen.add(p._p)
    else:
        for s in doc.sections:
            if op == "margins":
                s.left_margin = s.right_margin = s.top_margin = s.bottom_margin = Mm(a["margin"])
            elif op == "landscape" and s.orientation != WD_ORIENT.LANDSCAPE:
                s.orientation = WD_ORIENT.LANDSCAPE
                s.page_width, s.page_height = s.page_height, s.page_width
    return local_office._save(doc, "docx")


def _box(slide, text, x, y, w, h):
    slide.shapes.add_textbox(x, y, w, h).text = text


def ppt(op, a, data, *, read_image=None):
    if op == "rollback" and a.get("path", "").lower().endswith(".zip"):
        data = [slide_design.restore(data[0], a.get("data", {}).get("version", 1))]
    deck = Presentation(local_office._source(data[0]))
    if len(deck.slides) > 500:
        raise ValueError
    if op in {"review", "redesign", "versions", "rollback"}:
        return slide_design.execute(op, deck, data, a.get("data", {}), read_image)
    slide = deck.slides[a["page"] - 1] if "page" in a else None
    if op == "masters":
        return {"masters": [[layout.name for layout in master.slide_layouts] for master in deck.slide_masters]}
    if op == "notes_export":
        return "txt", "\n\n".join(
            f"## {i}\n"
            + (s.notes_slide.notes_text_frame.text if s.has_notes_slide and s.notes_slide.notes_text_frame else "")
            for i, s in enumerate(deck.slides, 1)
        ).encode()
    if op == "merge":
        deck = Presentation()
        for body in data:
            for s in Presentation(local_office._source(body)).slides:
                if len(deck.slides) >= 500:
                    raise ValueError
                target = deck.slides.add_slide(deck.slide_layouts[6])
                _box(
                    target,
                    "\n".join(shape.text for shape in s.shapes if shape.has_text_frame),
                    SlideMm(10),
                    SlideMm(10),
                    deck.slide_width - SlideMm(20),
                    deck.slide_height - SlideMm(20),
                )
    elif op == "duplicate":
        target = deck.slides.add_slide(
            next(
                layout
                for layout in deck.slide_layouts
                if not len(layout.placeholders) or all(p.placeholder_format.idx >= 10 for p in layout.placeholders)
            )
        )
        for shape in slide.shapes:
            if shape.has_text_frame:
                _box(target, shape.text, shape.left, shape.top, shape.width, shape.height)
    elif op == "chart":
        if len(a["labels"]) != len(a["amounts"]):
            raise ValueError
        chart = ChartData()
        chart.categories = a["labels"]
        chart.add_series(a["title"], a["amounts"])
        target = deck.slides.add_slide(deck.slide_layouts[0])
        target.shapes.add_chart(
            XL_CHART_TYPE.COLUMN_CLUSTERED,
            SlideMm(10),
            SlideMm(10),
            deck.slide_width - SlideMm(20),
            deck.slide_height - SlideMm(20),
            chart,
        )
    elif op == "textbox":
        _box(slide, a["text"], *(SlideMm(a[k]) for k in ("x", "y", "width", "height")))
    elif op == "align":
        left = min(shape.left for shape in slide.shapes)
        for shape in slide.shapes:
            shape.left = left
    elif op == "palette":
        for s in deck.slides:
            for shape in s.shapes:
                if shape.has_text_frame:
                    for p in shape.text_frame.paragraphs:
                        for run in p.runs:
                            run.font.color.rgb = RGBColor.from_string(a["color"][1:])
    elif op == "background":
        fill = slide.background.fill
        fill.solid()
        fill.fore_color.rgb = RGBColor.from_string(a["color"][1:])
    elif op == "numbers":
        for i, s in enumerate(deck.slides, 1):
            _box(
                s,
                str(i),
                deck.slide_width - SlideMm(24),
                deck.slide_height - SlideMm(12),
                SlideMm(22),
                SlideMm(11),
            )
    elif op in ("delete", "reorder"):
        ids = deck.slides._sldIdLst
        original = list(ids)
        if op == "delete":
            if len(original) < 2:
                raise ValueError
            node = original[a["page"] - 1]
            ids.remove(node)
            deck.part.drop_rel(node.rId)
        else:
            if sorted(a["pages"]) != list(range(1, len(original) + 1)):
                raise ValueError
            for i in a["pages"]:
                ids.append(original[i - 1])
    return local_office._save(deck, "pptx")
