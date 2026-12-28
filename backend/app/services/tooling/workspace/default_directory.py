"""Resolve desktop workspace defaults only for agents with existing directory access."""

import json
import os
import threading
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

from app.core.config import settings
from app.core.tenancy import DEFAULT_TENANT, current_tenant
from app.services.audit.service import AuditService
from app.services.tooling.workspace.local_directory import _snapshot, local_directory_grant_key

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.models.entities import Agent

_lock = threading.Lock()


def default_path() -> Path:
    return Path("C:/.prism") if os.name == "nt" else Path.home() / ".prism"


def _save_binding(config: Path, original: str | None, entries: dict) -> None:
    config.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=config.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
        # Do not overwrite a selection made while preparing the default directory.
        if (config.read_text(encoding="utf-8") if config.exists() else None) != original:
            raise OSError("Directory configuration changed")
        temp.replace(config)
    finally:
        temp.unlink(missing_ok=True)


def resolve_directory(db: "Session", agent: "Agent") -> dict:
    result = {"path": "", "default": False, "valid": False, "changed": False}
    if (
        agent.local_directory_access not in {"read", "edit"}
        or current_tenant() != DEFAULT_TENANT
        or not settings.local_directory_config_file
    ):
        return result
    config = Path(settings.local_directory_config_file)
    with _lock:
        try:
            original = config.read_text(encoding="utf-8") if config.exists() else None
            try:
                entries = json.loads(original or "{}")
            except json.JSONDecodeError:
                # Plain paths are legacy explicit selections. Never replace damaged JSON.
                if not original or not Path(original.strip()).is_absolute():
                    return result
                entries = {"__legacy__": original.strip()}
            if not isinstance(entries, dict):
                return result
            selected = entries.get(agent.id, entries.get("__legacy__"))
            if selected is not None and (not isinstance(selected, str) or not selected):
                return result
            root = Path(selected) if selected else default_path()
            is_default = root == default_path()
            result.update(path=str(root), default=is_default)
            if is_default:
                root.mkdir(parents=True, exist_ok=True)
                if root.is_symlink() or root.is_junction() or not root.is_dir():
                    return result
                if not selected:
                    entries[agent.id] = str(root)
                    _save_binding(config, original, entries)
            key = local_directory_grant_key(agent.id)
            if is_default and key and key != agent.local_directory_grant_key:
                # Bind only the validated default, never a concurrently selected custom path.
                if key != _snapshot(agent.id, str(root))[1]:
                    return result
                agent.local_directory_grant_key = key
                AuditService(db).record(
                    action="agent.directory.default",
                    actor="system",
                    resource=f"agent:{agent.id}",
                    decision="allow",
                    detail={"access": agent.local_directory_access},
                )
                result["changed"] = True
            result["valid"] = bool(key and agent.local_directory_grant_key == key)
        except (OSError, ValueError):
            return result
    return result
