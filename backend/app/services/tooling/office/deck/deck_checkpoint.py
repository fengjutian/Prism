"""Short-lived local checkpoints. Never use snapshots as an authorization source."""

import hashlib
import io
import json
import logging
import os
import tempfile
import time
from copy import deepcopy
from pathlib import Path

from pptx import Presentation
from pptx.opc.constants import RELATIONSHIP_TYPE as RT

from app.core.config import settings

log = logging.getLogger(__name__)
TTL = 3600
LIMIT = 16 * 1024**2


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def has_source(value):
    if isinstance(value, dict):
        return any(
            k in {"template", "template_artifact_id", "picture", "picture_artifact_id", "assets", "asset"}
            or has_source(v)
            for k, v in value.items()
        )
    return isinstance(value, list) and any(map(has_source, value))


class Checkpoint:
    def __init__(self, work, args):
        self.path = None
        self.keys = []
        self.ready = set()
        self.fallback = set()
        # visual_plan.assets contains suggestions, not resolved input files.
        if not work or not work.scope or has_source({k: v for k, v in args.items() if k != "visual_plan"}):
            return
        specs = args["slides"]
        self.keys = [digest(s) for s in specs]
        global_options = {
            k: v for k, v in args.items() if k not in ("slides", "visual_plan", "locked_pages", "polished_pages")
        }
        name = digest([1, work.scope, global_options, len(specs), specs[0]["title"]])
        folder = Path(settings.artifact_dir).expanduser().resolve() / ".ppt-checkpoints"
        try:
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            for old in folder.glob("*.partial"):
                if old.stat().st_mtime < time.time() - TTL:
                    old.unlink(missing_ok=True)
            self.path = folder / (name + ".partial")
            work.snapshots.add(self.path)
        except OSError:
            log.warning("PPT checkpoint directory unavailable")

    def restore(self, base):
        if not self.path or not self.path.is_file():
            return base
        try:
            with self.path.open("rb") as f:
                header = json.loads(f.readline(16384))
                body = f.read(LIMIT + 1)
            if len(body) > LIMIT or hashlib.sha256(body).hexdigest() != header["digest"]:
                return base
            saved = Presentation(io.BytesIO(body))
            if len(saved.slides) != len(self.keys):
                return base
            ready = {i for i, k in enumerate(self.keys) if header["keys"][i] == k}
            if not ready:
                return base
            for i in range(len(self.keys)):
                if i not in ready:
                    reset_slide(saved, base, i)
            self.ready = ready
            self.fallback = ready.intersection(header["fallback"])
            return saved
        except Exception:
            log.warning("Discarding unreadable PPT checkpoint")
            return base

    def save(self, deck):
        if not self.path:
            return
        buffer = io.BytesIO()
        deck.save(buffer)
        body = buffer.getvalue()
        if len(body) > LIMIT:
            return
        header = {
            "keys": [k if i in self.ready else None for i, k in enumerate(self.keys)],
            "fallback": sorted(self.fallback),
            "digest": hashlib.sha256(body).hexdigest(),
        }
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as f:
                tmp = Path(f.name)
                f.write(json.dumps(header).encode() + b"\n")
                f.write(body)
            os.replace(tmp, self.path)
        except OSError:
            log.warning("PPT checkpoint write failed")
        finally:
            if tmp:
                tmp.unlink(missing_ok=True)


def reset_slide(deck, base, index):
    """Restore the untouched slide XML and clear stale chart, media and note relationships."""
    slide = deck.slides[index]
    for rel in list(slide.part.rels.values()):
        if rel.reltype != RT.SLIDE_LAYOUT:
            slide.part.rels.pop(rel.rId)
    from_base = base.slides[index]
    slide.part._element = deepcopy(from_base._element)
    slide.part.__dict__.pop("slide", None)
    slide.part.__dict__.pop("notes_slide", None)
    return deck.slides[index]
