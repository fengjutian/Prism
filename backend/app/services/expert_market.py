"""专家市场：打包发布、安装、卸载。

包格式（**只有提示词与文本，不含可执行代码**）：

```json
{
  "name": "ops-pack", "version": "1.0.0", "description": "...", "author": "...",
  "skills": [{"name": "sop", "description": "...", "instructions": "..."}],
  "agents": [{"name": "巡检", "system_prompt": "...", "skills": ["sop"],
              "welcome_message": "...", "quick_prompts": [{"title": "..."}]}]
}
```

三个刻意取舍：

1. **包是单个 JSON 文件**，不是 zip：内容就是 manifest 本身，没有可执行文件，
   也就不存在解包穿越/符号链接那一类攻击面。
2. **市场按租户隔离**：发布进当前租户，别的租户看不到；跨租户分发留给远端 registry。
3. **卸载只删「没被改过」的资源**：拿安装时存的快照逐字段比对，改过就跳过，
   不覆盖用户内容。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.models.entities import (
    Agent,
    ExpertInstallation,
    ExpertPackage,
    ExpertPackageVersion,
    Skill,
)
from app.services.storage import get_storage_backend

MAX_PACKAGE_BYTES = 2 * 1024 * 1024
MAX_AGENTS = 20
MAX_SKILLS = 50
MAX_INSTRUCTIONS_CHARS = 20_000
MAX_PROMPT_CHARS = 20_000
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{1,79}$")
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+([.-][0-9A-Za-z.-]+)?$")


def _validate_manifest(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_PACKAGE_BYTES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"专家包超过上限（{MAX_PACKAGE_BYTES // 1024 // 1024} MB）",
            status_code=413,
        )
    try:
        manifest = json.loads(raw)
    except (ValueError, json.JSONDecodeError) as exc:
        raise AppError(ErrorCode.VALIDATION_ERROR, "专家包不是合法 JSON", status_code=422) from exc
    if not isinstance(manifest, dict):
        raise AppError(ErrorCode.VALIDATION_ERROR, "专家包必须是 JSON 对象", status_code=422)

    name = str(manifest.get("name") or "").strip()
    version = str(manifest.get("version") or "").strip()
    if not NAME_RE.match(name):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "包名需为 2–80 位小写字母/数字/.-_",
            status_code=422,
        )
    if not VERSION_RE.match(version):
        raise AppError(ErrorCode.VALIDATION_ERROR, "版本号需形如 1.0.0", status_code=422)
    if manifest.get("knowledge"):
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "本轮专家包不支持知识库资源（只支持 agents / skills）",
            status_code=422,
        )

    skills = manifest.get("skills") or []
    agents = manifest.get("agents") or []
    if not isinstance(skills, list) or not isinstance(agents, list):
        raise AppError(ErrorCode.VALIDATION_ERROR, "agents / skills 必须是数组", status_code=422)
    if len(skills) > MAX_SKILLS or len(agents) > MAX_AGENTS:
        raise AppError(ErrorCode.VALIDATION_ERROR, "包内资源数量超限", status_code=422)
    if not skills and not agents:
        raise AppError(ErrorCode.VALIDATION_ERROR, "包内没有任何 Agent 或技能", status_code=422)

    for item in skills:
        if not isinstance(item, dict) or not str(item.get("name") or "").strip():
            raise AppError(ErrorCode.VALIDATION_ERROR, "技能缺少 name", status_code=422)
        if len(str(item.get("instructions") or "")) > MAX_INSTRUCTIONS_CHARS:
            raise AppError(ErrorCode.VALIDATION_ERROR, "技能 instructions 过长", status_code=422)
    for item in agents:
        if not isinstance(item, dict) or not str(item.get("name") or "").strip():
            raise AppError(ErrorCode.VALIDATION_ERROR, "Agent 缺少 name", status_code=422)
        if len(str(item.get("system_prompt") or "")) > MAX_PROMPT_CHARS:
            raise AppError(ErrorCode.VALIDATION_ERROR, "Agent system_prompt 过长", status_code=422)

    return manifest


def _verify_signature(raw: bytes, signature: str | None) -> bool:
    if not signature:
        return False
    key = (settings.secrets_key or "").strip()
    if not key:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "包带了签名，但服务端没有配置 SECRETS_KEY，无法校验",
            status_code=422,
        )
    expected = hmac.new(key.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature.strip().lower(), expected):
        raise AppError(ErrorCode.VALIDATION_ERROR, "专家包签名校验失败", status_code=422)
    return True


def publish(
    db: Session,
    raw: bytes,
    *,
    uploaded_by: str | None = None,
) -> tuple[ExpertPackage, ExpertPackageVersion]:
    manifest = _validate_manifest(raw)
    name = str(manifest["name"])
    version = str(manifest["version"])
    signature = manifest.get("signature")
    signed = _verify_signature(raw, signature)
    digest = hashlib.sha256(raw).hexdigest()

    package = db.scalar(select(ExpertPackage).where(ExpertPackage.name == name))
    if package is None:
        package = ExpertPackage(
            name=name,
            description=str(manifest.get("description") or ""),
            author=str(manifest.get("author") or "") or None,
        )
        db.add(package)
        db.flush()
    else:
        package.description = str(manifest.get("description") or package.description)

    existing = db.scalar(
        select(ExpertPackageVersion).where(
            ExpertPackageVersion.package_id == package.id,
            ExpertPackageVersion.version == version,
        )
    )
    if existing is not None:
        if existing.sha256 == digest:
            return package, existing
        raise AppError(
            ErrorCode.CONFLICT,
            f"版本 {version} 已存在且内容不同；请升级版本号",
            status_code=409,
        )

    key = f"expert-packages/{package.id}/{version}.json"
    get_storage_backend().write_bytes(key, raw)
    row = ExpertPackageVersion(
        package_id=package.id,
        version=version,
        manifest=manifest,
        sha256=digest,
        size_bytes=len(raw),
        storage_key=key,
        signature=str(signature) if signature else None,
        signed=signed,
    )
    db.add(row)
    db.flush()
    return package, row


def list_packages(db: Session) -> list[dict[str, Any]]:
    packages = list(db.scalars(select(ExpertPackage).order_by(ExpertPackage.name)).all())
    installs = {
        row.package_id: row
        for row in db.scalars(select(ExpertInstallation)).all()
    }
    result = []
    for package in packages:
        latest = db.scalar(
            select(ExpertPackageVersion)
            .where(ExpertPackageVersion.package_id == package.id)
            .order_by(ExpertPackageVersion.created_at.desc())
            .limit(1)
        )
        installation = installs.get(package.id)
        result.append(
            {
                "id": package.id,
                "name": package.name,
                "description": package.description,
                "author": package.author,
                "latest_version": latest.version if latest else None,
                "signed": bool(latest.signed) if latest else False,
                "installed_version": installation.version if installation else None,
                "updated_at": package.updated_at,
            }
        )
    return result


def get_package(db: Session, name: str) -> tuple[ExpertPackage, list[ExpertPackageVersion]]:
    package = db.scalar(select(ExpertPackage).where(ExpertPackage.name == name))
    if package is None:
        raise AppError(ErrorCode.NOT_FOUND, "专家包不存在", status_code=404)
    versions = list(
        db.scalars(
            select(ExpertPackageVersion)
            .where(ExpertPackageVersion.package_id == package.id)
            .order_by(ExpertPackageVersion.created_at.desc())
        ).all()
    )
    return package, versions


def _pick_version(
    db: Session, package_id: str, version: str | None
) -> ExpertPackageVersion:
    statement = select(ExpertPackageVersion).where(
        ExpertPackageVersion.package_id == package_id
    )
    if version:
        statement = statement.where(ExpertPackageVersion.version == version)
    else:
        statement = statement.order_by(ExpertPackageVersion.created_at.desc())
    row = db.scalar(statement.limit(1))
    if row is None:
        raise AppError(ErrorCode.NOT_FOUND, "专家包版本不存在", status_code=404)
    return row


def install(
    db: Session,
    name: str,
    *,
    version: str | None = None,
    installed_by: str | None = None,
) -> dict[str, Any]:
    package, _versions = get_package(db, name)
    row = _pick_version(db, package.id, version)
    existing = db.scalar(
        select(ExpertInstallation).where(ExpertInstallation.package_id == package.id)
    )
    if existing is not None:
        raise AppError(
            ErrorCode.CONFLICT,
            f"该租户已安装 {name}（v{existing.version}），请先卸载",
            status_code=409,
        )

    manifest = row.manifest or {}
    created_skills: list[dict[str, Any]] = []
    for item in manifest.get("skills") or []:
        skill_name = str(item.get("name") or "").strip()
        existing_skill = db.scalar(select(Skill).where(Skill.name == skill_name))
        if existing_skill is not None:
            raise AppError(
                ErrorCode.CONFLICT,
                f"技能 {skill_name} 已存在，安装会覆盖租户内容，已中止",
                status_code=409,
            )
        skill = Skill(
            name=skill_name,
            description=str(item.get("description") or ""),
            instructions=str(item.get("instructions") or ""),
        )
        db.add(skill)
        db.flush()
        created_skills.append(
            {"id": skill.id, "name": skill.name, "instructions": skill.instructions}
        )

    created_agents: list[dict[str, Any]] = []
    for item in manifest.get("agents") or []:
        agent = Agent(
            name=str(item.get("name") or "").strip()[:120],
            description=str(item.get("description") or "") or None,
            system_prompt=str(item.get("system_prompt") or "You are a helpful assistant."),
            model=str(item.get("model") or settings.model_name),
            skill_names=[str(name) for name in (item.get("skills") or [])],
            welcome_message=str(item.get("welcome_message") or "") or None,
            quick_prompts=list(item.get("quick_prompts") or []),
        )
        db.add(agent)
        db.flush()
        created_agents.append(
            {
                "id": agent.id,
                "name": agent.name,
                "system_prompt": agent.system_prompt,
            }
        )

    installation = ExpertInstallation(
        package_id=package.id,
        version_id=row.id,
        version=row.version,
        resources={"agents": created_agents, "skills": created_skills},
        installed_by=installed_by,
    )
    db.add(installation)
    db.flush()
    return {
        "package": package.name,
        "version": row.version,
        "agents": len(created_agents),
        "skills": len(created_skills),
        "installation_id": installation.id,
    }


def uninstall(db: Session, name: str) -> dict[str, Any]:
    package, _versions = get_package(db, name)
    installation = db.scalar(
        select(ExpertInstallation).where(ExpertInstallation.package_id == package.id)
    )
    if installation is None:
        raise AppError(ErrorCode.NOT_FOUND, "该租户没有安装这个专家包", status_code=404)

    deleted: list[str] = []
    skipped: list[str] = []
    resources = installation.resources or {}
    for snapshot in resources.get("skills") or []:
        skill = db.get(Skill, snapshot.get("id"))
        if skill is None:
            continue
        if skill.name == snapshot.get("name") and skill.instructions == snapshot.get("instructions"):
            db.delete(skill)
            deleted.append(f"skill:{skill.name}")
        else:
            skipped.append(f"skill:{snapshot.get('name')}")
    for snapshot in resources.get("agents") or []:
        agent = db.get(Agent, snapshot.get("id"))
        if agent is None:
            continue
        if agent.name == snapshot.get("name") and agent.system_prompt == snapshot.get("system_prompt"):
            db.delete(agent)
            deleted.append(f"agent:{agent.name}")
        else:
            skipped.append(f"agent:{snapshot.get('name')}")

    db.delete(installation)
    db.flush()
    return {"package": package.name, "deleted": deleted, "skipped": skipped}


__all__ = [
    "MAX_PACKAGE_BYTES",
    "get_package",
    "install",
    "list_packages",
    "publish",
    "uninstall",
]
