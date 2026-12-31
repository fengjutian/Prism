"""Authorized relative inputs and artifact-only outputs for desktop tools."""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import tempfile
from contextlib import suppress
from datetime import datetime
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from pptx import Presentation
from prism_tools import execution as prism_execution
from prism_tools import extensions as prism_extensions
from prism_tools.engines.advanced import advanced_office
from prism_tools.engines.local import local_office, local_visual

from app.core.errors import AppError, ErrorCode
from app.models.entities import Run
from app.services.artifacts.service import ArtifactStore, CollectedArtifact
from app.services.conversations.upload_refs import check_report_source
from app.services.tooling import (
    api_examples,
    api_lab,
    developer_catalog,
    developer_local,
    quality_catalog,
    site_review,
    workflow_review,
)
from app.services.tooling.core.work_progress import current
from app.services.tooling.office.advanced import advanced_catalog, advanced_local
from app.services.tooling.office.deck import (
    deck_actions,
    deck_advisor,
    deck_canvas,
    deck_delivery,
    deck_direction,
    deck_library,
    deck_optics,
    deck_pipeline,
    deck_studio,
)
from app.services.tooling.office.deck.deck_preview import preview_copy
from app.services.tooling.office.local import local_catalog, local_data, local_zip
from app.services.tooling.office.pro import pro_catalog, pro_local
from app.services.tooling.office.shared import document_inputs
from app.services.tooling.workspace.local_directory import read_local_bytes


def process(name, args, grant, *, sources=None):
    def read_input(path):
        if sources and path in sources:
            return sources[path].read_bytes()
        return read_local_bytes(path, grant_key=grant)

    if name in deck_pipeline.TOOLS or (name == "ppt.create" and any("notes" in s for s in args["slides"])):
        return deck_pipeline.run(name, args, read_input)
    if name in prism_extensions.TOOLS:
        result = prism_execution.execute(
            name,
            args,
            read_bytes=read_input,
            repository=None,
            secret=None,
        )
        return {"items": result} if isinstance(result, list) else result
    if name in quality_catalog.TOOLS:
        prefix, op = name.split(".")
        return (site_review if prefix == "site" else workflow_review).process(op, args, grant)
    if name in api_examples.TOOLS:
        return api_lab.execute(None, grant, name, args)
    if name in developer_catalog.LOCAL:
        return developer_local.process(name, args, grant)
    kind, op = name.split(".")
    if name in pro_catalog.TOOLS:
        return pro_local.process(kind, op, args, grant, inputs=sources)
    if name in advanced_catalog.TOOLS:
        return advanced_local.process(kind, op, args, grant, read=read_input if sources else None)
    if kind == "file":
        return local_data.inspect_files(op, args, grant, read=read_input if sources else None)
    if kind == "data":
        return local_data.transform(op, args, grant, read=read_input if sources else None)
    paths = args.get("paths", [args["path"]] if "path" in args else [])
    inputs = []
    remaining = 32 * 1024**2
    extensions = {
        "word": (".docx",),
        "ppt": (".pptx",),
        "excel": (".xlsx",),
        "video": (".mp4",),
        "pdf": (".pdf",),
        "image": (".jpg", ".jpeg", ".png", ".webp"),
    }
    for path in paths:
        if Path(path).suffix.lower() not in extensions["image" if name == "pdf.images" else kind]:
            raise ValueError
        data = read_input(path)
        remaining -= len(data)
        if remaining < 0:
            raise ValueError
        inputs.append(data)
    if kind == "image":
        return local_visual.image(op, args, inputs)
    if kind == "pdf":
        return local_visual.pdf(op, args, inputs)
    if kind == "video":
        return local_visual.video(op, args, inputs[0])
    handler = {"excel": local_office.excel, "word": local_office.word, "ppt": local_office.ppt}[kind]
    return handler(op, args, inputs[0] if inputs else None)


def _ppt_inputs(db, args):
    return document_inputs.resolve_documents(db, "ppt.redesign", args)[1]


async def execute(db, invocation_id, run_id, name, args, grant):
    if name.startswith(("zip.", "tar.", "gzip.", "archive7z.", "rar.", "zip_aes.")):
        return await local_zip.execute(db, invocation_id, run_id, name, args, grant)
    try:
        if name == "ppt.icon_library":
            return deck_canvas.lookup(args)
        if name == "ppt.layout_candidates":
            return {
                "pages": [
                    {"page": n, "options": deck_studio.candidates(s)} for n, s in enumerate(args["slides"], 1)
                ]
            }
        if name in {"ppt.design_memory", "ppt.save_design"}:
            if name == "ppt.design_memory" and args.get("image_query"):
                matches = deck_library.rank(deck_library.catalog(db), args["image_query"])
                return {"images": [meta for meta, _ in matches[:12]]}
            return deck_advisor.profile(db, args, write=name == "ppt.save_design")
        if name in {"ppt.plan", "ppt.storyboard", "ppt.create_deck"}:
            args = deck_advisor.personal_settings(db, args)
        route = (
            deck_advisor.connection(db, run_id)
            if name in {"ppt.create_deck", "ppt.content_reduce", "ppt.ai_review"} and args.get("independent")
            else None
        )
        if name == "ppt.content_reduce":
            return await deck_advisor.summarize(route, args)
        selections = []
        if name == "ppt.create_deck":
            args = deck_direction.assign_assets(args)
            if args.get("use_library"):
                args, selections = await asyncio.to_thread(
                    deck_library.select_assets, args, deck_library.catalog(db)
                )
        fields = local_catalog.TOOLS[name][1].split()
        run = db.get(Run, run_id) if db is not None and run_id else None
        if run and run.conversation_id and name in {"word.create_report", "word.create"}:
            check_report_source(db, run)
        args, sources = document_inputs.resolve_documents(
            db, name, args, fields, conversation_id=run.conversation_id if run else None
        )
        automatic = name == "ppt.create_deck" and "variants" not in args and not args.get("independent")
        if name == "ppt.create_deck":
            args = deck_pipeline.structured_slides(args)
        if name == "ppt.create_deck" and shutil.which("soffice"):
            args = {
                **args,
                "variants": args.get("variants", 3 if automatic else 2),
                "auto_redesign": "variants" not in args,
                "automatic": automatic,
            }

            def generate(options):
                return process(name, options, grant, sources=sources)

            @lru_cache(maxsize=1)
            def preview(data):
                try:
                    return advanced_office._office_pdf(".pptx", preview_copy(data))[1]
                except Exception as exc:
                    raise AppError(
                        ErrorCode.TOOL_EXECUTION_FAILED,
                        "PPT 预览转换失败，请检查文件或 LibreOffice。",
                        status_code=422,
                    ) from exc

            def inspect(data):
                return deck_pipeline._inspect(
                    "ppt.validate",
                    Presentation(BytesIO(data)),
                    data,
                    {"reference_text": args.get("reference_text", "")},
                    pdf_bytes=preview(data),
                )

            def sheet(data, pages):
                return deck_actions._sheet([(data, pages)], deck_pipeline._RENDER_LOCK, pdf_bytes=preview(data))[1]

            task = deck_advisor.choose(args, generate, inspect, sheet, route)
        else:
            task = asyncio.to_thread(process, name, args, grant, sources=sources)
        timeout = min(600, 85 + 30 * (len(args["slides"]) // 6)) if name == "ppt.create_deck" else 85
        result = await asyncio.wait_for(task, timeout=timeout)
        if isinstance(result, dict):
            if name in {"ppt.validate", "ppt.finalize"} and args.get("path", "").startswith("artifact:"):
                result["validated_artifact_id"] = args["path"].removeprefix("artifact:").partition(".")[0]
            return result
        ext, body, *metadata = result
        if name in {"ppt.create_deck", "ppt.create", "ppt.regenerate_slide"}:
            if name != "ppt.create_deck" and shutil.which("soffice"):
                try:
                    report = await asyncio.to_thread(
                        deck_pipeline.run, "ppt.validate", {"path": "preview.pptx"}, lambda _: body
                    )
                    metadata.append({**report, "review_status": "technical_only"})
                except AppError:
                    metadata.append({"review_status": "render_failed"})
            if not metadata:
                metadata.append({"review_status": "renderer_unavailable"})
            if name == "ppt.create_deck":
                metadata[0].setdefault("visual_plan", args["visual_plan"])
                if args.get("use_library"):
                    metadata[0]["library_selections"] = selections
                if "picture_audit" not in metadata[0] and "rendered_pages" not in metadata[0]:
                    pictures = await asyncio.to_thread(lambda: deck_optics.audit(Presentation(BytesIO(body))))
                    if pictures:
                        metadata[0]["picture_audit"] = pictures
            if args.get("independent") and not route:
                metadata[0]["visual_status"] = "model_unavailable"
            if name == "ppt.regenerate_slide":
                metadata[0]["edited_pages"] = [item["page"] for item in args.get("edits", [args])]
                page_count = len(Presentation(BytesIO(body)).slides)
            else:
                page_count = len(args["slides"])
            deck_delivery.gate(metadata[0], page_count, require_visual=bool(args.get("independent")))
            if name == "ppt.create_deck" and (work := current.get()):
                metadata[0]["generation"] = {
                    "built_pages": sorted(work.built),
                    "resumed_pages": sorted(work.resumed),
                    "fallback_pages": sorted(work.simplified),
                    "batches": deck_delivery.batches(page_count),
                }
        if name == "ppt.ai_review" and args.get("independent"):
            metadata[0]["independent"] = await deck_advisor.grade(route, body, metadata[0])
        if not 0 < len(body) <= 16 * 1024**2:
            raise ValueError
    except document_inputs.InvalidArtifact as exc:
        artifact_id = exc.args[0]
        raise AppError(
            ErrorCode.TOOL_ARGUMENTS_INVALID, f"输入产物 {artifact_id} 不存在或不可用", status_code=422
        ) from exc
    except AppError:
        raise
    except FileNotFoundError as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED, "请检查输入文件及 FFmpeg、FFprobe 是否可用。", status_code=422
        ) from exc
    except Exception as exc:
        raise AppError(
            ErrorCode.TOOL_EXECUTION_FAILED, "处理失败，请检查文件格式、大小、页码或操作参数。", status_code=422
        ) from exc
    with tempfile.TemporaryDirectory() as folder:
        stem = name.replace(".", "-")
        if ext == "pptx":
            stem = deck_delivery.topic(body, stem)
            label = deck_delivery.delivery_label(stem, metadata[0] if metadata else {})
            stem = stem.removesuffix("_测试稿") + f"_{label}" + datetime.now().strftime("_%Y-%m-%d_%H%M%S")
        filename = f"{stem}.{ext}"
        source = Path(folder) / filename
        source.write_bytes(body)
        rows = ArtifactStore(db).persist(
            invocation_id=invocation_id,
            run_id=run_id,
            tool_name=name,
            artifacts=[CollectedArtifact(filename, source, len(body), hashlib.sha256(body).hexdigest())],
        )
    if not rows:
        raise AppError(ErrorCode.TOOL_EXECUTION_FAILED, "文件未能保存到产物中心", status_code=422)
    if name == "ppt.create_deck" and (work := current.get()):
        ready = metadata[0].get("passed", False)
        work.update("ready" if ready else "draft", page_count, page_count)
        if ready:
            for snapshot in work.snapshots:
                with suppress(OSError):
                    snapshot.unlink(missing_ok=True)
    output = {"artifact_id": rows[0].id, "filename": filename, "size": len(body)}
    if metadata:
        output["review_request" if name == "ppt.ai_review" else "validation"] = metadata[0]
    if name == "ppt.ai_review":
        status = metadata[0].get("independent", {}).get("status", "awaiting_vision")
        output.update(artifacts=[{"artifact_id": rows[0].id, "path": filename}], review_status=status)
    source_ref = args.get("baseline" if name == "ppt.chart_from_excel" else "path", "")
    if ext == "pptx" and name.startswith("ppt.") and source_ref.startswith("artifact:"):
        output["source_artifact_id"] = source_ref.removeprefix("artifact:").partition(".")[0]
    return output
