"""Versioned capability inheritance. This module never writes policy rules."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime

from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.core.tool_bindings import check_binding_count
from app.core.tool_scope import scope_of
from app.models.entities import ToolCatalog, ToolCatalogItem, ToolDefinition
from app.schemas.agents import ToolSyncPlan
from app.services.agents.catalog import agent_templates
from app.services.agents.catalog.template_state import snapshot
from app.services.agents.catalog.tool_packages import PACKAGES
from app.services.audit.service import AuditService, agent_actor


def _digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def _packages(db):
    groups = dict(PACKAGES)
    labels = {}
    if settings.tool_catalog_enabled:
        for item in db.scalars(select(ToolCatalog)):
            key = "catalog:" + item.id
            groups[key] = []
            labels[key] = item.name
        for entry in db.scalars(
            select(ToolCatalogItem).order_by(ToolCatalogItem.position, ToolCatalogItem.tool_name)
        ):
            key = "catalog:" + entry.catalog_id
            if key in groups:
                groups[key].append(entry.tool_name)
    return groups, labels


def _latest(state, request):
    link = request.template
    if link and state.get("slug") and (link.slug, link.locale) != (state["slug"], state.get("locale", "zh")):
        raise AppError(ErrorCode.CONFLICT, "模板已更新，请重新检查后再保存。", status_code=409)
    slug = link.slug if link else state.get("slug")
    locale = link.locale if link else state.get("locale", "zh")
    if not slug:
        return {}
    template = agent_templates.get_catalog().get(slug, locale=locale)
    if not template:
        return None
    latest = snapshot(template)
    if link and link.version != latest["version"]:
        raise AppError(ErrorCode.CONFLICT, "模板已更新，请重新检查后再保存。", status_code=409)
    return latest


def preview(db, agent, request):
    state = getattr(agent, "template_state", None) or {}
    saved = state.get("tool_sync", {})
    groups, labels = _packages(db)
    current = list(agent.tool_names or [])
    selected = list(dict.fromkeys(request.packages if request.packages is not None else saved.get("packages", [])))
    mode = request.mode or saved.get("mode", "review")
    existing = saved.get("managed", state.get("baseline", {}).get("tool_names", []))
    latest = _latest(state, request)
    template = (latest or {}).get("baseline", {})
    missing = [p for p in selected + template.get("tool_packages", []) if p not in groups]
    members = {p: groups[p] for p in selected if p in groups}
    desired = list(
        dict.fromkeys([*template.get("tool_names", []), *(n for names in members.values() for n in names)])
    )
    # Reconcile edits made by other clients since the previous sync, including the tool center.
    manual = set(saved.get("manual", [])) & set(current)
    manual.update(set(current) - set(existing))
    excluded = set(saved.get("excluded", []))
    if scope_of(agent) == "allowlist":
        excluded.update(set(existing) - set(current))
    excluded.difference_update(current)
    if request.tool_names is not None:
        check_binding_count(request.tool_names)
        draft = set(request.tool_names)
        manual.update(draft - set(current))
        manual.intersection_update(draft)
        excluded.update(set(existing) - draft)
        excluded.difference_update(draft)
    if request.excluded is not None:
        excluded = set(request.excluded)
    pinned = mode == "pinned"
    if pinned:
        desired = list(existing)
        selected = saved.get("packages", [])
        members = saved.get("members", {})
    declared = set(desired) | manual
    # Do not activate a tool if the package or template has disappeared.
    invalid = not pinned and (latest is None or bool(missing))
    if invalid:
        desired = list(existing)
        declared = set(desired) | manual
    order = list(dict.fromkeys([*current, *(request.tool_names or []), *desired]))
    new = [n for n in order if n in declared and n not in excluded]
    if len(new) > settings.agent_tool_binding_limit:
        registered = set()
    else:
        registered = (
            set(db.scalars(select(ToolDefinition.name).where(ToolDefinition.name.in_(new)))) if new else set()
        )
    unknown = sorted(set(new) - registered) if len(new) <= settings.agent_tool_binding_limit else []
    version = _digest([desired, members])
    record = {
        "mode": mode,
        "packages": selected,
        "members": members,
        "managed": desired,
        "manual": sorted(manual - excluded),
        "excluded": sorted(excluded),
        "version": version,
    }
    revision = _digest(
        [state, current, scope_of(agent), record, new, (latest or {}).get("version"), unknown, invalid]
    )
    return {
        "revision": revision,
        "version": version,
        "current_version": saved.get("version") or _digest([existing, {}]),
        "latest_template": (latest or {}).get("version"),
        "packages": groups,
        "labels": labels,
        "missing_packages": missing,
        "template_missing": latest is None,
        "invalid": invalid,
        "unknown": unknown,
        "limit": settings.agent_tool_binding_limit,
        "record": record,
        "next": new,
        "added": [n for n in new if n not in current],
        "removed": [n for n in current if n not in new],
        "declared": list(dict.fromkeys([*desired, *sorted(manual)])),
    }


def _save(agent, plan):
    record = {**plan["record"], "synced_at": datetime.now(UTC).isoformat()}
    agent.template_state = {**(agent.template_state or {}), "tool_sync": record}
    agent.tool_names = plan["next"]


def apply_sync(db, agent, request):
    plan = preview(db, agent, request)
    if request.revision != plan["revision"]:
        raise AppError(ErrorCode.CONFLICT, "能力配置已变化，请重新检查后再保存。", status_code=409)
    if plan["invalid"]:
        raise AppError(ErrorCode.VALIDATION_ERROR, "模板或工具包不可用，请重新选择。", status_code=422)
    check_binding_count(plan["next"])
    if request.template and not (agent.template_state or {}).get("slug"):
        state = _latest({}, request)
        agent.template_state = {**state, **(agent.template_state or {})}
    _save(agent, plan)


def refresh_automatic(db, agent):
    state = getattr(agent, "template_state", None) or {}
    saved = state.get("tool_sync", {})
    if saved.get("mode") != "auto" or scope_of(agent) != "allowlist":
        return
    plan = preview(db, agent, ToolSyncPlan())
    if plan["invalid"] or len(plan["next"]) > plan["limit"]:
        return
    if saved["version"] == plan["version"] and not plan["added"] and not plan["removed"]:
        return
    _save(agent, plan)
    AuditService(db).record(
        action="agent.tools.sync",
        actor=agent_actor(agent.id),
        resource=f"agent:{agent.id}",
        decision="allow",
        reason="按已配置的自动同步策略更新工具绑定",
        detail={
            "from": saved["version"],
            "to": plan["version"],
            "added": plan["added"],
            "removed": plan["removed"],
        },
    )
    db.flush()
