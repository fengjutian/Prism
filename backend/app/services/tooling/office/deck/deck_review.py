"""Rendered verification is independent of scores supplied by the reviewing agent."""

import hashlib
import io

from pptx import Presentation
from pptx.enum.text import MSO_AUTO_SIZE
from pptx.util import Pt
from prism_tools.engines.local import local_office

from app.services.tooling.office.deck import deck_delivery

WEIGHTS = {
    "composition": 20,
    "hierarchy": 15,
    "brevity": 15,
    "relevance": 15,
    "color": 10,
    "alignment": 10,
    "consistency": 10,
    "readability": 5,
}
BLOCKERS = {"outside", "overlap", "missing_text", "missing_notes", "clipped", "blank"}
ACTIONS = ["fit", "emphasize_title", "align", "rewrite", "replace_image", "none"]
OPTIONS = {
    "render_check": {"type": "boolean"},
    "source_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
    "max_rounds": {"type": "integer", "minimum": 1, "maximum": 3},
    "reviews": {
        "type": "array",
        "minItems": 1,
        "maxItems": 100,
        "items": {
            "type": "object",
            "required": ["page", "scores", "action"],
            "additionalProperties": False,
            "properties": {
                "page": {"type": "integer", "minimum": 1, "maximum": 100},
                "scores": {
                    "type": "object",
                    "required": list(WEIGHTS),
                    "additionalProperties": False,
                    "properties": {k: {"type": "integer", "minimum": 0, "maximum": v} for k, v in WEIGHTS.items()},
                },
                "action": {"type": "string", "enum": ACTIONS},
                "reason": {"type": "string", "maxLength": 300},
            },
        },
    },
}


def review_request(body, pages, total):
    return {
        "source_sha256": hashlib.sha256(body).hexdigest(),
        "pages": pages,
        "total_pages": total,
        "rubric": WEIGHTS,
        "threshold": deck_delivery.PASS_SCORE,
        "actions": ACTIONS,
        "status": "awaiting_vision",
    }


def _adjust(slide, action):
    if action == "emphasize_title" and slide.shapes.title is not None:
        frame = slide.shapes.title.text_frame
        for p in frame.paragraphs:
            p.font.bold = True
            p.font.size = max(p.font.size or Pt(0), Pt(30))
        frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
    if action == "fit":
        for shape in slide.shapes:
            if shape.has_text_frame and shape.text.strip():
                shape.text_frame.word_wrap = True
                shape.text_frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE


def _issues(row):
    return {tuple(issue) for issue in row["issues"] if issue[0] in BLOCKERS}


def review_scores(digest, pages, args):
    reviews = {}
    for item in args.get("reviews", []):
        n = item["page"]
        if args.get("source_sha256") != digest or n not in pages or n in reviews:
            raise ValueError
        scores = item["scores"]
        if scores.keys() != WEIGHTS.keys() or any(not 0 <= scores[k] <= v for k, v in WEIGHTS.items()):
            raise ValueError
        reviews[n] = {
            "score": sum(scores.values()),
            "scores": scores,
            "action": item["action"],
            "reason": item.get("reason", ""),
        }

    return reviews


def final_gate(report, body, args):
    if not (args.get("require_vision") or args.get("reviews")):
        report["review_status"] = "technical_only"
        return
    digest = hashlib.sha256(body).hexdigest()
    pages = [row["page"] for row in report["pages"]]
    reviews = review_scores(digest, pages, args)
    pending = [
        n
        for n in pages
        if n not in reviews or reviews[n]["score"] < deck_delivery.PASS_SCORE or reviews[n]["action"] != "none"
    ]
    report.update(
        technical_passed=report["passed"],
        passed=report["passed"] and not pending,
        review_status="awaiting_vision" if pending else "agent_reported",
        needs_vision=pending,
        agent_reviews=reviews,
        source_sha256=digest,
    )
    if "rendered_pages" in report:
        report.update(
            visual_score=min((r["score"] for r in reviews.values()), default=0), visual_passed=not pending
        )
        deck_delivery.gate(report, len(pages), require_visual=True)


def optimize(body, pages, args, inspect, repair):
    digest = hashlib.sha256(body).hexdigest()
    reviews = review_scores(digest, pages, args)

    def check(data):
        return inspect("ppt.validate", Presentation(io.BytesIO(data)), data, {})

    best = check(body)
    history = []
    changed = set()
    for turn in range(min(3, args.get("max_rounds", 3))):
        deck = Presentation(io.BytesIO(body))
        selected = []
        for n in pages:
            row = best["pages"][n - 1]
            action = reviews.get(n, {}).get("action") if not turn else None
            slide = deck.slides[n - 1]
            if _issues(row) or action == "align":
                repair(deck, slide)
            elif action not in ("emphasize_title", "fit") and row["score"] >= deck_delivery.PASS_SCORE:
                continue
            _adjust(slide, action or "fit")
            selected.append(n)
        if not selected:
            break
        candidate = local_office._save(deck, "pptx")[1]
        after = check(candidate)
        pairs = list(zip(best["pages"], after["pages"], strict=True))
        safe = not after["errors"] and all(
            b["score"] >= a["score"] and not (_issues(b) - _issues(a)) for a, b in pairs
        )
        better = any(b["score"] > a["score"] for a, b in pairs)
        requested = not turn and any(
            reviews.get(n, {}).get("action") in ("fit", "align", "emphasize_title") for n in selected
        )
        accept = safe and (better or requested)
        history.append(
            {
                "round": turn + 1,
                "pages": selected,
                "before": best["score"],
                "after": after["score"],
                "accepted": accept,
            }
        )
        if not accept:
            break
        body, best = candidate, after
        changed.update(selected)
        if not better:
            break
    pending = sorted(
        n
        for n in pages
        if n not in reviews
        or n in changed
        or reviews[n]["score"] < deck_delivery.PASS_SCORE
        or reviews[n]["action"] != "none"
    )
    best.update(
        technical_passed=best["passed"],
        source_sha256=digest,
        output_sha256=hashlib.sha256(body).hexdigest(),
        agent_reviews=reviews,
        rounds=history,
        needs_vision=pending,
        review_status="awaiting_vision" if pending else "agent_reported",
        passed=best["passed"] and not pending and len(pages) == len(best["pages"]),
    )
    best["visual_passed"] = not pending and len(pages) == len(best["pages"])
    if "rendered_pages" in best:
        deck_delivery.gate(best, len(best["pages"]), require_visual=True)
    return "pptx", body, best
