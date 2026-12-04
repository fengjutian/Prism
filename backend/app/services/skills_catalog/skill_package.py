"""技能包（整包资源）的安装/卸载，以及本地 SkillHub 市场。

**信任边界是本模块最需要认真读的部分。**

技能 = 提示词文本 + 静态资源，**不是可执行代码**。所以技能的安装/上传用租户级
权限 `write:skills` 就够了——它和「租户管理员能编辑技能正文」是同一信任级别。
插件市场不一样：插件是可以跑的代码，那里才需要平台超管（见
`app/services/integrations/plugin_market.py`）。这条线不能混。

包格式：一个 zip（或目录），根目录或它的一层子目录里放 `SKILL.md`。
`SKILL.md` 的 frontmatter 交给既有的 `parse_skill_markdown` 解析——不重写解析器，
免得出现两套「技能名长什么样」的规则。

包里可以带**资源文件**（模板、示例、图表等），但只能是静态数据：后缀走白名单，
可执行后缀一律拒绝。技能包里不该有能跑的东西——那是插件的活儿。

落盘分两处：

- 技能正文进数据库（`Skill.instructions`），和手工创建的技能没有区别；
- 资源文件进文件系统 `<artifact_dir>/skills/<tenant_id>/<skill_name>/`，
  写入、列举、删除都走存储后端（`app/services/storage/`），默认的本地实现
  与抽象化之前逐字节一致。

资源目录刻意按租户分层：卸载时按租户删自己的目录，不会误伤别的租户。
"""

from __future__ import annotations

import io
import logging
import os
import shutil
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, ErrorCode
from app.core.tenancy import current_tenant
from app.models.entities import Skill
from app.services.artifacts.service import artifact_root, safe_relative_path
from app.services.skills_catalog.skill_import import parse_skill_markdown
from app.services.storage.base import StorageKeyError
from app.services.storage.registry import get_storage_backend

logger = logging.getLogger(__name__)


def _safe_relative_path(raw: str) -> str | None:
    """`safe_relative_path` 的防御性包装：非法路径一律当成「不可用」。

    上游那个函数对 `"."` 会抛 IndexError——`PurePosixPath(".").parts` 是空的，
    取 `parts[0]` 就越界了。而 `"."` 在这里不是理论情况：zip 成员名可以是它，
    URL 路径段也可以是它（`GET /api/v1/skill-hub/.`）。裸抛出去就是一个 500。

    包起来之后语义统一：**路径判不出来 = 拒绝**，跟别的非法路径一样。
    """
    try:
        return safe_relative_path(raw)
    except (IndexError, ValueError):
        logger.warning("非法路径已拒绝", extra={"fields": {"path": raw[:200]}})
        return None

# 包定义文件名。放在包根目录或它的一层子目录里。
SKILL_FILE_NAME = "SKILL.md"

# 上传包体积上限。技能包是提示词 + 少量静态资源，不该是几十兆的东西。
MAX_PACKAGE_BYTES = 16 * 1024 * 1024
# 单个包里最多多少个文件——防「解压炸弹」（几万个空文件）。
MAX_PACKAGE_FILES = 200
# 解压后总大小上限。zip 可以把 1 MB 压成几 KB，只看压缩包大小挡不住膨胀。
MAX_UNCOMPRESSED_BYTES = 64 * 1024 * 1024

# 资源文件后缀白名单：只放静态数据（文本、表格、图片、文档）。
ALLOWED_RESOURCE_SUFFIXES = frozenset(
    {
        ".md",
        ".txt",
        ".json",
        ".csv",
        ".yaml",
        ".yml",
        ".html",
        ".htm",
        ".pdf",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".svg",
        ".webp",
        ".xlsx",
        ".docx",
    }
)

# 可执行后缀：白名单本来就不含它们，但单独列出来是为了给出**明确的**拒绝理由，
# 而不是让用户看到一句「不支持的文件类型」。
EXECUTABLE_SUFFIXES = frozenset(
    {
        ".py",
        ".sh",
        ".bash",
        ".bat",
        ".cmd",
        ".ps1",
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".jar",
        ".node",
        ".pyc",
        ".com",
        ".scr",
        ".msi",
    }
)


@dataclass(frozen=True)
class HubEntry:
    """SkillHub 里的一个条目（一个技能包）。"""

    id: str
    name: str
    description: str
    # 条目在 hub 目录下的那一层（删除条目时删的就是它）。
    directory: Path
    # 装着 SKILL.md 的那一层（包根目录或它的一层子目录）。
    package_dir: Path
    # 资源文件清单（相对 package_dir 的 POSIX 路径，不含 SKILL.md）。
    resource_files: tuple[str, ...]

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "resource_files": list(self.resource_files),
        }


# ---------------------------------------------------------------------------
# 目录
# ---------------------------------------------------------------------------


def hub_root() -> Path:
    """SkillHub 根目录。

    从环境变量 `SKILL_HUB_DIR` 读；为空时用仓库内置的 `backend/hub/skills`。

    这里刻意**不**走 `settings`：hub 目录是运维投放内容的地方，不是运行时配置，
    加一个 settings 字段要动 `app/core/config.py`（正在被别人改）。真要变成正式
    配置项，该加的字段是 `skill_hub_dir: str = ""`（照 `plugin_market_dir` 的写法），
    然后把这里换成 `settings.skill_hub_dir`。
    """
    configured = (os.environ.get("SKILL_HUB_DIR") or "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parents[3] / "hub" / "skills"


def _relative_resource_dir(tenant_id: str, skill_name: str) -> str:
    """资源目录相对 artifact 根的路径（存进 `Skill.package_dir`）。

    存相对路径而不是绝对路径：部署目录变了以后，老数据仍然指向正确的地方。
    """
    relative = _safe_relative_path(f"skills/{tenant_id}/{skill_name}")
    if relative is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"技能名不合法，无法作为目录名：{skill_name!r}",
            status_code=422,
        )
    return relative


# ---------------------------------------------------------------------------
# 校验
# ---------------------------------------------------------------------------


def _check_resource_suffix(relative: str) -> None:
    """资源文件的后缀必须在白名单里，可执行后缀一律拒绝。"""
    suffix = Path(relative).suffix.lower()
    if suffix in EXECUTABLE_SUFFIXES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"技能包里不允许可执行文件：{relative}",
            status_code=422,
        )
    if suffix not in ALLOWED_RESOURCE_SUFFIXES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"技能包里包含不支持的文件类型：{relative}",
            status_code=422,
        )


def _is_symlink(member: zipfile.ZipInfo) -> bool:
    """zip 里的符号链接：解出来就是个指向目录外的链接，直接拒绝。"""
    return member.create_system == 3 and (member.external_attr >> 16) & 0o170000 == 0o120000


def _extract_zip(data: bytes, destination: Path) -> None:
    """把 zip 解到 destination，**逐个成员**校验路径与类型。

    不使用 `zipfile.extractall`：它的 zip-slip 漏洞会把 `../../` 写到目标目录外面。

    校验与写入分成两段：先把**所有**成员校验完，再开始写。这样一个包里有任何
    一个坏成员时，磁盘上不会留下半截文件。
    """
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "技能包不是合法的 zip 文件", status_code=422
        ) from exc

    with archive:
        members = [member for member in archive.infolist() if not member.is_dir()]
        if len(members) > MAX_PACKAGE_FILES:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"技能包里的文件数超过上限（{MAX_PACKAGE_FILES}）",
                status_code=413,
            )
        total = sum(member.file_size for member in members)
        if total > MAX_UNCOMPRESSED_BYTES:
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"技能包解压后超过体积上限（{MAX_UNCOMPRESSED_BYTES // (1024 * 1024)} MB）",
                status_code=413,
            )

        # 先全量校验：路径（zip-slip）、符号链接、后缀白名单。
        for member in members:
            relative = _safe_relative_path(member.filename)
            if relative is None:
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    f"技能包里包含非法路径：{member.filename}",
                    status_code=422,
                )
            if _is_symlink(member):
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    f"技能包里不允许符号链接：{member.filename}",
                    status_code=422,
                )
            if relative != SKILL_FILE_NAME:
                _check_resource_suffix(relative)

        # 校验通过后才写盘。
        for member in members:
            relative = _safe_relative_path(member.filename)
            if relative is None:  # pragma: no cover - 上面已经拦过
                continue
            target = destination / relative
            resolved = target.resolve()
            if not resolved.is_relative_to(destination.resolve()):
                raise AppError(
                    ErrorCode.VALIDATION_ERROR,
                    f"技能包里包含非法路径：{member.filename}",
                    status_code=422,
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                with archive.open(member) as source, target.open("wb") as sink:
                    shutil.copyfileobj(source, sink)
            except RuntimeError as exc:  # 加密包
                raise AppError(
                    ErrorCode.VALIDATION_ERROR, "技能包是加密的，无法安装", status_code=422
                ) from exc


def _locate_package_dir(root: Path) -> Path:
    """找到装着 `SKILL.md` 的那一层：根目录或它的一层子目录。"""
    if (root / SKILL_FILE_NAME).is_file():
        return root
    for child in sorted(root.iterdir()):
        if child.is_dir() and (child / SKILL_FILE_NAME).is_file():
            return child
    raise AppError(
        ErrorCode.VALIDATION_ERROR,
        f"技能包里没有 {SKILL_FILE_NAME}（包根目录或它的一层子目录里应当有）",
        status_code=422,
    )


def _parse_skill_md(package_dir: Path):
    """读 `SKILL.md` 并交给既有解析器。"""
    path = package_dir / SKILL_FILE_NAME
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, f"{SKILL_FILE_NAME} 读不出来", status_code=422
        ) from exc
    return parse_skill_markdown(text)


def _scan_resources(package_dir: Path) -> list[tuple[str, Path]]:
    """列出包里的资源文件（不含 SKILL.md），**不做**后缀校验。

    用 `os.walk(followlinks=False)` 而不是 `rglob`：hub 目录是运维能直接放
    文件的地方，目录软链会让 `rglob` 无限递归下去。
    """
    resources: list[tuple[str, Path]] = []
    for dirpath, dirnames, filenames in os.walk(package_dir, followlinks=False):
        dirnames.sort()
        for filename in sorted(filenames):
            path = Path(dirpath) / filename
            relative = _safe_relative_path(path.relative_to(package_dir).as_posix())
            if relative is None:
                continue
            if relative == SKILL_FILE_NAME:
                continue
            resources.append((relative, path))
    # 排序：os.walk 的遍历顺序取决于目录项，列表接口的输出必须是稳定的。
    resources.sort()
    return resources


def _resource_files(package_dir: Path) -> list[tuple[str, Path]]:
    """列出并**严格校验**包里的资源文件。

    校验在这里（而不是只在上传时）是因为 hub 目录是运维能直接放文件的地方：
    绕过上传接口塞进来的可执行文件，必须在安装这一步被挡住。
    """
    resources = _scan_resources(package_dir)
    for relative, path in resources:
        if path.is_symlink():
            raise AppError(
                ErrorCode.VALIDATION_ERROR,
                f"技能包里不允许符号链接：{relative}",
                status_code=422,
            )
        _check_resource_suffix(relative)
    if len(resources) > MAX_PACKAGE_FILES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"技能包里的文件数超过上限（{MAX_PACKAGE_FILES}）",
            status_code=413,
        )
    return resources


# ---------------------------------------------------------------------------
# SkillHub
# ---------------------------------------------------------------------------


def _read_entry(directory: Path) -> HubEntry | None:
    """把 hub 里的一个目录读成条目；坏条目返回 None（跳过，不拖垮整个市场）。

    这里用**宽松**扫描：条目里带了不该有的文件（例如运维直接往 hub 目录里
    塞了个 `.py`），列表照样能看到它——真正拦住它的是安装那一步的严格校验，
    那样调用方拿到的是一句「可执行文件不允许」，而不是一个莫名其妙的 404。
    """
    try:
        package_dir = _locate_package_dir(directory)
        create = _parse_skill_md(package_dir)
    except AppError as exc:
        logger.warning(
            "hub 条目无效，已跳过",
            extra={"fields": {"directory": directory.name, "reason": exc.message}},
        )
        return None
    resources = _scan_resources(package_dir)
    return HubEntry(
        id=directory.name,
        name=create.name,
        description=create.description,
        directory=directory,
        package_dir=package_dir,
        resource_files=tuple(relative for relative, _ in resources),
    )


def list_hub_entries(query: str = "") -> list[HubEntry]:
    """列出 hub 条目，可按关键词过滤。

    hub 是**全局共享**的目录（不属于任何租户），所以这里不做租户过滤。
    """
    root = hub_root()
    if not root.is_dir():
        return []

    entries: list[HubEntry] = []
    for directory in sorted(root.iterdir()):
        if not directory.is_dir():
            continue
        entry = _read_entry(directory)
        if entry is None:
            continue
        entries.append(entry)

    keyword = (query or "").strip().lower()
    if keyword:
        entries = [entry for entry in entries if _matches(entry, keyword)]
    return entries


def _matches(entry: HubEntry, keyword: str) -> bool:
    haystack = " ".join(
        [entry.id, entry.name, entry.description, " ".join(entry.resource_files)]
    ).lower()
    return keyword in haystack


def find_hub_entry(entry_id: str) -> HubEntry | None:
    """按 id 找一个 hub 条目。"""
    if not entry_id or "/" in entry_id or "\\" in entry_id:
        return None
    if _safe_relative_path(entry_id) is None:
        return None
    directory = hub_root() / entry_id
    if not directory.is_dir():
        return None
    return _read_entry(directory)


def publish_package(data: bytes, filename: str = "") -> HubEntry:
    """把一个 zip 技能包放进 hub 目录。

    条目 id 取 `SKILL.md` 里的技能名——它已经过了技能名的字符集校验，
    天然可以当目录名。
    """
    if not data:
        raise AppError(ErrorCode.VALIDATION_ERROR, "技能包为空", status_code=422)
    if len(data) > MAX_PACKAGE_BYTES:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"技能包超过体积上限（{MAX_PACKAGE_BYTES // (1024 * 1024)} MB）",
            status_code=413,
        )

    with tempfile.TemporaryDirectory(prefix="skill-hub-") as tmp:
        staging = Path(tmp)
        _extract_zip(data, staging)
        package_dir = _locate_package_dir(staging)
        create = _parse_skill_md(package_dir)
        entry_id = create.name

        root = hub_root()
        root.mkdir(parents=True, exist_ok=True)
        target = root / entry_id
        if target.exists():
            raise AppError(
                ErrorCode.CONFLICT, f"市场里已经有技能包 {entry_id}", status_code=409
            )
        shutil.copytree(package_dir, target)

    logger.info("已发布技能包", extra={"fields": {"entry": entry_id, "filename": filename}})
    entry = find_hub_entry(entry_id)
    if entry is None:  # pragma: no cover - 刚发布却找不到，说明有并发删除
        raise AppError(ErrorCode.NOT_FOUND, f"市场里没有技能包 {entry_id}", status_code=404)
    return entry


def delete_hub_entry(entry_id: str) -> None:
    """从 hub 目录移除一个条目。"""
    if not entry_id or "/" in entry_id or "\\" in entry_id:
        raise AppError(ErrorCode.NOT_FOUND, f"市场里没有技能包 {entry_id}", status_code=404)
    if _safe_relative_path(entry_id) is None:
        raise AppError(ErrorCode.NOT_FOUND, f"市场里没有技能包 {entry_id}", status_code=404)
    directory = hub_root() / entry_id
    if not directory.is_dir():
        raise AppError(ErrorCode.NOT_FOUND, f"市场里没有技能包 {entry_id}", status_code=404)
    shutil.rmtree(directory)
    logger.info("已删除 hub 技能包", extra={"fields": {"entry": entry_id}})


# ---------------------------------------------------------------------------
# 安装 / 卸载
# ---------------------------------------------------------------------------


def install_package(db: Session, entry: HubEntry) -> Skill:
    """把 hub 条目装进**当前租户**：建技能 + 资源落盘。

    同名技能已存在时拒绝（409），不静默覆盖——覆盖掉的是用户可能已经改了
    正文的技能，那比"装不上"糟糕得多。
    """
    tenant = current_tenant()
    create = _parse_skill_md(entry.package_dir)
    resources = _resource_files(entry.package_dir)

    existing = db.scalar(select(Skill).where(Skill.name == create.name))
    if existing is not None:
        raise AppError(
            ErrorCode.CONFLICT, f"技能 {create.name} 已存在", status_code=409
        )

    relative_dir = ""
    if resources:
        relative_dir = _prepare_resource_dir(tenant, create.name)
        backend = get_storage_backend()
        for relative, source in resources:
            backend.write_from(f"{relative_dir}/{relative}", source)

    skill = Skill(
        name=create.name,
        description=create.description,
        instructions=create.instructions,
        enabled=True,
        package_source=f"hub:{entry.id}",
        package_dir=relative_dir,
    )
    db.add(skill)
    db.flush()
    logger.info(
        "已安装技能包",
        extra={"fields": {"entry": entry.id, "skill": create.name, "tenant": tenant}},
    )
    return skill


def install_online_zip(db: Session, data: bytes, entry_id: str) -> Skill:
    if len(data) > MAX_PACKAGE_BYTES:
        raise AppError(ErrorCode.VALIDATION_ERROR, "技能包超过体积上限", status_code=413)
    with tempfile.TemporaryDirectory(prefix="skillhub-online-") as tmp:
        root = Path(tmp)
        _extract_zip(data, root)
        return install_from_directory(db, _locate_package_dir(root), source_label=f"hub:{entry_id}")


def install_from_directory(db: Session, package_dir: Path, *, source_label: str) -> Skill:
    """把一个**已经解好的技能目录**装进当前租户。

    与 `install_package` 同一套解析、资源落盘与冲突校验，区别只在来源：
    那个是市场条目，这个是外部来源（URL / git 仓库）解出来的目录。

    `source_label` 决定 `Skill.package_source`：市场条目是 `hub:<id>`，
    外部来源是 `url:<地址>` 或 `git:<地址>`——**不带 `hub:` 前缀**，
    所以它们不会出现在「已安装技能包」列表里（那里只列市场装的包）。
    """
    tenant = current_tenant()
    create = _parse_skill_md(package_dir)
    resources = _resource_files(package_dir)

    existing = db.scalar(select(Skill).where(Skill.name == create.name))
    if existing is not None:
        raise AppError(
            ErrorCode.CONFLICT, f"技能 {create.name} 已存在", status_code=409
        )

    relative_dir = ""
    if resources:
        relative_dir = _prepare_resource_dir(tenant, create.name)
        backend = get_storage_backend()
        for relative, source in resources:
            backend.write_from(f"{relative_dir}/{relative}", source)

    skill = Skill(
        name=create.name,
        description=create.description,
        instructions=create.instructions,
        enabled=True,
        package_source=source_label,
        package_dir=relative_dir,
    )
    db.add(skill)
    db.flush()
    logger.info(
        "已安装外部技能",
        extra={"fields": {"skill": create.name, "source": source_label, "tenant": tenant}},
    )
    return skill


def _prepare_resource_dir(tenant_id: str, skill_name: str) -> str:
    """准备资源目录，返回相对 artifact 根的路径。

    目录的清理与写入都走存储后端。这里保留「路径不越界」的校验：越界与否
    是**文件系统**属性（符号链接），协议层表达不了。
    """
    relative = _relative_resource_dir(tenant_id, skill_name)
    root = artifact_root()
    target = (root / relative).resolve()
    if not target.is_relative_to(root) or target == root:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            f"技能名不合法，无法作为目录名：{skill_name!r}",
            status_code=422,
        )
    # 同名技能不存在但目录残留（上次卸载到一半）：先清干净再写。
    get_storage_backend().delete_prefix(relative)
    return relative


def remove_package_files(relative_dir: str) -> None:
    """删掉技能的资源目录。目录不在 artifact 根之内就什么都不做。"""
    if not relative_dir:
        return
    relative = _safe_relative_path(relative_dir)
    if relative is None:
        return
    try:
        get_storage_backend().delete_prefix(relative)
    except StorageKeyError:
        logger.warning(
            "资源目录越界，已跳过删除", extra={"fields": {"package_dir": relative_dir}}
        )


def installed_resource_files(skill: Skill) -> list[str]:
    """已安装技能的资源文件清单。

    资源目录里的文件按「相对资源目录」的路径返回——与抽象化之前一致
    （后端给的是相对存储根的 key，这里把前缀去掉）。
    """
    if not skill.package_dir:
        return []
    relative = _safe_relative_path(skill.package_dir)
    if relative is None:
        return []
    prefix = f"{relative}/"
    keys = get_storage_backend().list_keys(relative)
    return sorted(key[len(prefix) :] for key in keys if key.startswith(prefix))


def installed_entry_ids(db: Session) -> set[str]:
    """当前租户已经装上的 hub 条目 id 集合。

    刻意走**实体查询**：租户过滤挂在 ORM 实体上，只取列的写法不一定带得上它
    （理由见 `app/services/skills_catalog/skills.py` 的 `find_referencing_agents`）。
    """
    skills = db.scalars(select(Skill).where(Skill.package_source != "")).all()
    return {
        source.split(":", 1)[1]
        for skill in skills
        for source in [skill.package_source]
        if source.startswith("hub:") and ":" in source
    }
