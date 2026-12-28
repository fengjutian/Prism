"""Bounded, read-only handoff from approved predecessor manifests."""

import asyncio
import hashlib
from pathlib import PurePosixPath

from sqlalchemy import select

from app.models.entities import Run, ToolArtifact
from app.services.artifacts.service import can_read_artifact, stored_path

MAX_BYTES = 32768
TEXT_FORMATS = {".txt", ".md", ".json", ".csv"}


class DependencyUnavailable(Exception):
    """One generic failure for absent, inaccessible, or altered inputs."""


def validate_names(names):
    if not isinstance(names, list) or not 1 <= len(names) <= 4:
        raise DependencyUnavailable
    for name in names:
        if (
            not isinstance(name, str)
            or not 1 <= len(name) <= 200
            or "/" in name
            or "\\" in name
            or PurePosixPath(name).suffix.lower() not in TEXT_FORMATS
        ):
            raise DependencyUnavailable
    if len(set(names)) != len(names):
        raise DependencyUnavailable


def _read(item):
    try:
        path = stored_path(item)
        if not path:
            raise DependencyUnavailable
        with path.open("rb") as stream:
            raw = stream.read(item.size_bytes + 1)
        if len(raw) != item.size_bytes or hashlib.sha256(raw).hexdigest() != item.sha256:
            raise DependencyUnavailable
        text = raw.decode("utf-8-sig")
        if not text.strip() or "\x00" in text:
            raise DependencyUnavailable
        return text
    except (OSError, UnicodeError) as exc:
        raise DependencyUnavailable from exc


def validate_versions(names, versions):
    if not isinstance(versions, dict) or any(
        name not in names
        or not isinstance(pin, str)
        or len(pin) != 64
        or any(c not in "0123456789abcdef" for c in pin)
        for name, pin in versions.items()
    ):
        raise DependencyUnavailable


async def read_inputs(db, parent_run_id, inputs, names, versions=None):
    validate_names(names)
    versions = {} if versions is None else versions
    validate_versions(names, versions)
    remaining = MAX_BYTES
    documents = []
    for name in names:
        matches = [
            (source["index"], ref)
            for source in inputs
            for ref in source.get("verified_outputs", [])
            if ref.get("name") == name
        ]
        if name in versions:
            matches = [pair for pair in matches if pair[1].get("sha256") == versions[name]]
        if len(matches) != 1:
            raise DependencyUnavailable
        index, ref = matches[0]
        item = db.scalar(
            select(ToolArtifact)
            .join(Run, Run.id == ToolArtifact.run_id)
            .where(
                ToolArtifact.id == ref["artifact_id"],
                ToolArtifact.run_id == ref["run_id"],
                Run.parent_run_id == parent_run_id,
                Run.agent_id == ToolArtifact.agent_id,
                Run.status == "succeeded",
                ToolArtifact.sensitivity == "L1",
            )
            .execution_options(populate_existing=True)
        )
        if (
            item is None
            or not can_read_artifact(db, item)
            or PurePosixPath(item.path).name != name
            or item.sha256 != ref["sha256"]
            or item.size_bytes != ref["size"]
            or not 0 < item.size_bytes <= remaining
        ):
            raise DependencyUnavailable
        remaining -= item.size_bytes
        documents.append(
            {"index": index, "artifact_id": item.id, "name": name, "content": await asyncio.to_thread(_read, item)}
        )
    return documents


def version_catalog(results):
    files = {}
    for outcome in results:
        result = outcome.get("result") or {}
        if outcome["status"] != "succeeded" or not (result.get("quality") or {}).get("accepted"):
            continue
        for ref in result.get("verified_outputs") or []:
            if ref.get("name") and ref.get("sha256"):
                versions = files.setdefault(ref["name"], {})
                versions.setdefault(ref["sha256"], []).append(
                    {"index": outcome["index"], "artifact_id": ref["artifact_id"]}
                )
    return [
        {"name": name, "conflict": len(versions) > 1, "versions": versions} for name, versions in files.items()
    ]
