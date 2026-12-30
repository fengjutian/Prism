"""Bounded generation with a single lossless layout fallback per page."""

from copy import deepcopy
from io import BytesIO

from pptx import Presentation

from app.core.errors import AppError, ErrorCode
from app.services.tooling.core.work_progress import current
from app.services.tooling.office.deck import deck_checkpoint, deck_delivery


def simpler(spec):
    if "table" in spec or "type" in spec:
        return None
    if "elements" in spec:
        items = deepcopy(spec["elements"])
        if len(items) > 8:
            return None
        cols = 1 if len(items) <= 2 else 2
        rows = (len(items) + cols - 1) // cols
        for i, item in enumerate(items):
            row, col = divmod(i, cols)
            item["box"] = [0.05 + col * 0.46, 0.21 + row * 0.72 / rows, 0.9 / cols - 0.01, 0.72 / rows - 0.02]
        return {**spec, "elements": items}
    if "visual" in spec or "layout" in spec:
        return None
    parts = [spec["text"]]
    for block in spec.get("blocks", []):
        parts.extend([block.get("heading", ""), block["body"]])
    return {"title": spec["title"], "text": "\n".join(filter(None, parts)), "notes": spec.get("notes", "")}


def generate(deck, args, build):
    work = current.get()
    specs = args["slides"]
    count = len(specs)
    checkpoint = deck_checkpoint.Checkpoint(work, args)
    if not work:
        for i, spec in enumerate(specs):
            build(deck, deck.slides[i], spec, i)
        return deck
    work.update("plan", 0, count)
    source = BytesIO()
    deck.save(source)
    base = deck
    deck = checkpoint.restore(base)
    if deck is base:
        deck = Presentation(BytesIO(source.getvalue()))
    work.resumed.update(i + 1 for i in checkpoint.ready)
    work.simplified.update(i + 1 for i in checkpoint.fallback)
    failed = []
    for batch in deck_delivery.batches(count):
        changed = False
        for n in batch:
            i = n - 1
            if i in checkpoint.ready:
                work.update("resume", n, count)
                continue
            spec = specs[i]
            slide = deck.slides[i]
            try:
                build(deck, slide, spec, i)
            except (ValueError, IndexError, KeyError, OverflowError):
                slide = deck_checkpoint.reset_slide(deck, base, i)
                replacement = None if args.get("preserve_layout") else simpler(spec)
                try:
                    if replacement is None:
                        raise ValueError
                    if "elements" in replacement:
                        build(deck, slide, replacement, i)
                    else:
                        slide.placeholders[1].text = replacement["text"]
                        if replacement["notes"]:
                            slide.notes_slide.notes_text_frame.text = replacement["notes"]
                except (ValueError, IndexError, KeyError, OverflowError):
                    deck_checkpoint.reset_slide(deck, base, i)
                    failed.append(n)
                    work.update("failed", n, count)
                    continue
                checkpoint.fallback.add(i)
                work.simplified.add(n)
            checkpoint.ready.add(i)
            work.built.add(n)
            changed = True
            work.update("fallback" if i in checkpoint.fallback else "build", n, count)
        if changed:
            checkpoint.save(deck)
    if failed:
        pages = ", ".join(map(str, failed))
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED,
            f"以下页面无法安全生成，请修正后继续：{pages}",
            status_code=422,
            details={"failed_pages": failed, "completed_pages": sorted(i + 1 for i in checkpoint.ready)},
        )
    return deck
