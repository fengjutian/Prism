"""技能来源：把 URL / git / SkillHub 条目变成可安装的技能包。

移植自 Octop 的 skill-manager 脚本（MIT License, Copyright (c) Octop contributors），
原始路径：`src/octop/infra/agents/builtin_skills/skill-manager/scripts/manage_skills.py`。
移植的是**取来源与安全解包**那一层（`_safe_relative` / `_extract_zip` /
`_extract_tar` / `_download` / `_clone` / `_github_source` / `_skill_roots` /
`_validate_tree`），文件系统的安装/卸载/回收站那一层没有搬——我们没有
「工作区 skills 目录」这个概念，技能在数据库里。

## 与上游的关键差别：安全边界

Octop 的脚本跑在**隔离容器**里，操作的是工作区的 skills 目录，
本地路径对它来说是安全的。

我们的服务跑在**后端进程**里，差别是致命的：

- **不接受本地路径**。模型能让后端去读服务器上的任意路径，那是越权，
  不是「安装一个技能」。本地目录只作为内部实现存在（SkillHub 条目、
  解包后的临时目录）。
- **外网下载是 SSRF 面**。模型给的 URL 可能指向回环、内网服务或云元数据
  地址（`169.254.169.254`）。`_assert_public_url` 拦掉私有网段、回环、
  链路本地与保留地址；重定向之后**重新检查**（否则 `http://x/ → http://内网/` 就绕过去了）。
- 下载体积、解包文件数、解包后总大小都有上限，防解压炸弹。

自托管内网场景要访问内网源站时，用 `SKILL_SOURCE_ALLOW_PRIVATE_HOSTS=1`
显式放开——默认拒绝是有意的。
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import shutil
import socket
import stat
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote, urlparse

import yaml

from app.core.config import settings
from app.core.errors import AppError, ErrorCode

logger = logging.getLogger(__name__)

# 下载体积上限。技能包是提示词 + 少量资源，不该是几十兆的东西。
MAX_DOWNLOAD_BYTES = 64 * 1024 * 1024
# 解包后的文件数与总大小上限（防解压炸弹）。
MAX_FILES = 200
MAX_BYTES = 64 * 1024 * 1024
# 单次下载超时（秒）。
DOWNLOAD_TIMEOUT_SECONDS = 30
# git clone 超时（秒）。
CLONE_TIMEOUT_SECONDS = 120

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_CLOSING_FENCE = re.compile(r"^---[ \t]*$", re.MULTILINE)


class SkillSourceError(AppError):
    """取技能来源失败。"""

    def __init__(self, message: str, *, status_code: int = 422) -> None:
        super().__init__(ErrorCode.VALIDATION_ERROR, message, status_code=status_code)


@dataclass(frozen=True)
class SkillCandidate:
    """一个待安装的技能（已落在本地目录里）。"""

    name: str
    description: str
    # 装着 SKILL.md 的那一层。
    root: Path
    files: int
    bytes: int
    # 来源标识，用于写进 Skill.package_source。
    source: str


# ---------------------------------------------------------------------------
# URL 安全
# ---------------------------------------------------------------------------


def _allow_private_hosts() -> bool:
    """是否允许内网地址（自托管场景显式放开）。"""
    return bool(getattr(settings, "skill_source_allow_private_hosts", False))


def _is_forbidden_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """这个地址该不该被拒。

    拦的是**能打到本机或内网**的地址：回环、私有网段、链路本地（含云元数据
    地址 169.254.169.254）、保留地址与组播。

    用 `is_global` 做总闸而不是逐个列 `is_private/is_reserved`：后者漏掉了
    100.64.0.0/10（CGNAT / 部分云的内网段）——它既不是 private 也不是
    reserved，但同样不该被访问。
    """
    if not ip.is_global:
        return True
    # IPv4 映射的 IPv6（::ffff:127.0.0.1）也要拦。
    mapped = getattr(ip, "ipv4_mapped", None)
    return bool(mapped is not None and _is_forbidden_ip(mapped))


def _assert_public_host(host: str) -> None:
    """解析主机名，任一地址落在内网/回环/保留段就拒绝。"""
    if _allow_private_hosts():
        return
    try:
        infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise SkillSourceError(f"域名解析失败：{host}") from exc
    if not infos:
        raise SkillSourceError(f"域名解析失败：{host}")
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError as exc:
            raise SkillSourceError(f"域名解析出了非法地址：{host}") from exc
        if _is_forbidden_ip(ip):
            raise SkillSourceError(
                f"拒绝访问内网地址（{host} → {ip}）。"
                "自托管内网场景可设置 SKILL_SOURCE_ALLOW_PRIVATE_HOSTS=1 放开。"
            )


def _assert_public_url(url: str) -> None:
    """只允许公网地址；内网/回环/带凭证的 URL 一律拒绝。"""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise SkillSourceError(f"只支持 http/https 地址，收到 {parsed.scheme or '空'}")
    if parsed.username or parsed.password:
        raise SkillSourceError("地址里不能带用户名或密码")
    host = parsed.hostname
    if not host:
        raise SkillSourceError("地址里没有主机名")
    _assert_public_host(host)


def _assert_clone_url(url: str) -> None:
    """git clone 的地址检查。

    `git+http(s)://…` 与 `*.git` 以前只做协议白名单就交给 `git clone`，
    等于把「连不连内网」交给 git 决定——模型给一个内网地址就能从服务器
    的网络位置探测内网（盲 SSRF）。这里对**所有**克隆地址先做解析检查：
    http(s) 走完整 URL 校验，ssh/git 只校验主机解析结果（git@ 是协议的一部分，
    不能按「带凭证」拒绝），但仍拦住回环/RFC1918/元数据地址。
    """
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https", "ssh", "git"}:
        raise SkillSourceError(f"不支持的 git 地址协议：{parsed.scheme or '空'}")
    if parsed.password:
        raise SkillSourceError("git 地址里不能带密码")
    if parsed.scheme in {"http", "https"}:
        _assert_public_url(url)
        return
    host = parsed.hostname
    if not host:
        raise SkillSourceError("git 地址里没有主机名")
    _assert_public_host(host)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """重定向之后重新做一次地址检查。

    不检查的话，`http://example.com/ → http://127.0.0.1/` 就把 SSRF 绕过去了。
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _assert_public_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(_SafeRedirectHandler())


# ---------------------------------------------------------------------------
# 下载与解包
# ---------------------------------------------------------------------------


def _download(url: str, target: Path) -> None:
    """下载一个文件到 target，带体积上限。"""
    _assert_public_url(url)
    request = urllib.request.Request(url, headers={"User-Agent": "open-agent-os-skill-source/1.0"})
    total = 0
    try:
        with _opener().open(request, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response, target.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_DOWNLOAD_BYTES:
                    raise SkillSourceError("下载内容超过 64 MB 上限")
                output.write(chunk)
    except SkillSourceError:
        raise
    except urllib.error.HTTPError as exc:
        raise SkillSourceError(f"下载失败（HTTP {exc.code}）") from exc
    except (OSError, urllib.error.URLError) as exc:
        host = urlparse(url).hostname or "远端主机"
        raise SkillSourceError(f"下载失败：{host}") from exc


def _safe_relative(name: str) -> Path:
    """把归档成员名转成安全的相对路径；越界一律拒绝。"""
    if not name or "\\" in name or "\x00" in name:
        raise SkillSourceError(f"不安全的归档路径：{name!r}")
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts:
        raise SkillSourceError(f"不安全的归档路径：{name!r}")
    parts = [part for part in path.parts if part not in {"", "."}]
    if not parts:
        raise SkillSourceError(f"非法的归档路径：{name!r}")
    return Path(*parts)


def _safe_target(root: Path, name: str) -> Path:
    """解包目标必须在 root 之内。"""
    target = (root / _safe_relative(name)).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError as exc:
        raise SkillSourceError(f"归档路径越界：{name!r}") from exc
    return target


def _extract_zip(source: Path, target: Path) -> None:
    """解 zip。符号链接、越界路径、超量、异常压缩比全部拒绝。"""
    with zipfile.ZipFile(source) as archive:
        infos = archive.infolist()
        files = [info for info in infos if not info.is_dir()]
        if len(files) > MAX_FILES:
            raise SkillSourceError("压缩包里文件过多")
        if sum(info.file_size for info in files) > MAX_BYTES:
            raise SkillSourceError("压缩包解开后超过 64 MB")
        for info in infos:
            if stat.S_ISLNK(info.external_attr >> 16):
                raise SkillSourceError(f"压缩包里含符号链接：{info.filename}")
            destination = _safe_target(target, info.filename)
            if info.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
                continue
            if info.compress_size and info.file_size / info.compress_size > 1000:
                raise SkillSourceError(f"压缩比异常：{info.filename}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, destination.open("wb") as dst:
                shutil.copyfileobj(src, dst)


def _extract_tar(source: Path, target: Path) -> None:
    """解 tar。同样的安全校验。"""
    with tarfile.open(source) as archive:
        members = archive.getmembers()
        files = [member for member in members if member.isfile()]
        if len(files) > MAX_FILES:
            raise SkillSourceError("压缩包里文件过多")
        if sum(member.size for member in members if member.isfile()) > MAX_BYTES:
            raise SkillSourceError("压缩包解开后超过 64 MB")
        for member in members:
            destination = _safe_target(target, member.name)
            if member.isdir():
                destination.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isfile():
                raise SkillSourceError(f"不支持的归档条目：{member.name}")
            stream = archive.extractfile(member)
            if stream is None:
                raise SkillSourceError(f"读不出归档条目：{member.name}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            with stream, destination.open("wb") as dst:
                shutil.copyfileobj(stream, dst)


# ---------------------------------------------------------------------------
# git
# ---------------------------------------------------------------------------


def _github_source(url: str) -> tuple[str, str, str] | None:
    """GitHub 页面/tree/blob 地址 → (仓库地址, ref, 子目录)。"""
    parsed = urlparse(url)
    if parsed.hostname not in {"github.com", "www.github.com"}:
        return None
    parts = [unquote(part) for part in parsed.path.strip("/").split("/") if part]
    if len(parts) < 2:
        return None
    owner, repo = parts[0], parts[1].removesuffix(".git")
    ref = ""
    subpath = ""
    if len(parts) >= 4 and parts[2] in {"tree", "blob"}:
        ref = parts[3]
        subpath = "/".join(parts[4:])
        if parts[2] == "blob" and subpath.endswith("/SKILL.md"):
            subpath = subpath[: -len("/SKILL.md")]
        elif parts[2] == "blob" and subpath == "SKILL.md":
            subpath = ""
    return f"https://github.com/{owner}/{repo}.git", ref, subpath


def _clone(url: str, target: Path, *, ref: str = "") -> None:
    """浅克隆一个仓库。"""
    # 放在最前面：所有克隆路径（GitHub 页面、git+、*.git）都要先过地址检查。
    _assert_clone_url(url)
    executable = shutil.which("git")
    if executable is None:
        raise SkillSourceError("本机没有 git，无法从仓库安装技能", status_code=503)
    command = [executable, "clone", "--depth", "1", "--quiet"]
    if ref:
        command.extend(["--branch", ref])
    command.extend([url, str(target)])
    env = dict(os.environ)
    # 不弹交互式提示：没有凭证就直接失败，而不是挂住。
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "GCM_INTERACTIVE": "never"})
    try:
        result = subprocess.run(
            command,
            check=False,
            capture_output=True,
            text=True,
            timeout=CLONE_TIMEOUT_SECONDS,
            env=env,
        )
    except subprocess.TimeoutExpired as exc:
        raise SkillSourceError("git clone 超时") from exc
    except OSError as exc:
        raise SkillSourceError("无法启动 git") from exc
    if result.returncode:
        detail = (result.stderr or result.stdout or "").strip().splitlines()
        message = detail[-1][:200] if detail else f"退出码 {result.returncode}"
        raise SkillSourceError(f"git clone 失败：{message}")


# ---------------------------------------------------------------------------
# 技能发现与校验
# ---------------------------------------------------------------------------


def _manifest(text: str) -> dict[str, Any]:
    """解析 SKILL.md 的 YAML 文件头。"""
    match = re.match(r"^---\s*\n(.*?)\n---(?:\s*\n|$)", text, re.DOTALL)
    if match is None:
        raise SkillSourceError("SKILL.md 缺少 YAML 文件头")
    try:
        metadata = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as exc:
        raise SkillSourceError(f"SKILL.md 文件头不是合法 YAML：{exc}") from exc
    if not isinstance(metadata, dict):
        raise SkillSourceError("SKILL.md 文件头必须是映射")
    for field in ("name", "description"):
        if not str(metadata.get(field) or "").strip():
            raise SkillSourceError(f"SKILL.md 文件头缺少 {field}")
    return metadata


def _skill_roots(root: Path) -> list[Path]:
    """在来源目录里找出所有装着 SKILL.md 的技能目录。"""
    direct = root / "SKILL.md"
    manifests = [direct] if direct.is_file() else sorted(root.rglob("SKILL.md"))
    selected: list[Path] = []
    for manifest in manifests:
        relative = manifest.relative_to(root)
        if any(part.startswith(".") or part == "__MACOSX" for part in relative.parts):
            continue
        candidate = manifest.parent.resolve()
        if any(candidate == parent or candidate.is_relative_to(parent) for parent in selected):
            continue
        selected.append(candidate)
    if not selected:
        raise SkillSourceError("来源里没有找到 SKILL.md")
    return selected


def _validate_tree(root: Path) -> dict[str, Any]:
    """校验一个技能目录：不含符号链接、文件数与体积在上限内。"""
    if root.is_symlink() or not root.is_dir():
        raise SkillSourceError(f"技能目录不是普通目录：{root.name}")
    manifest_path = root / "SKILL.md"
    try:
        metadata = _manifest(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise SkillSourceError(f"读不出 {manifest_path.name}") from exc
    count = 0
    total = 0
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        current_path = Path(current)
        for dirname in list(dirnames):
            child = current_path / dirname
            if child.is_symlink():
                raise SkillSourceError(f"技能里含符号链接：{dirname}")
            if dirname == ".git":
                dirnames.remove(dirname)
        for filename in filenames:
            child = current_path / filename
            if child.is_symlink() or not child.is_file():
                raise SkillSourceError(f"技能里含不支持的文件：{filename}")
            count += 1
            total += child.stat().st_size
            if count > MAX_FILES:
                raise SkillSourceError("技能里文件过多")
            if total > MAX_BYTES:
                raise SkillSourceError("技能超过 64 MB")
    return {
        "name": str(metadata["name"]),
        "description": str(metadata["description"]),
        "files": count,
        "bytes": total,
    }


def _select_subpath(root: Path, subpath: str) -> Path:
    """在来源目录里定位子目录；越界拒绝。"""
    if not subpath:
        return root
    selected = (root / _safe_relative(subpath)).resolve()
    try:
        selected.relative_to(root.resolve())
    except ValueError as exc:
        raise SkillSourceError(f"子路径越界：{subpath!r}") from exc
    if not selected.exists():
        raise SkillSourceError(f"子路径不存在：{subpath}")
    return selected.parent if selected.is_file() and selected.name == "SKILL.md" else selected


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------


def _materialize_file(source: Path, target: Path) -> Path:
    """把下载到的文件变成技能目录（zip / tar / 单个 SKILL.md）。"""
    if zipfile.is_zipfile(source):
        unpacked = target / "unpacked"
        unpacked.mkdir(parents=True, exist_ok=True)
        _extract_zip(source, unpacked)
        return unpacked
    if tarfile.is_tarfile(source):
        unpacked = target / "unpacked"
        unpacked.mkdir(parents=True, exist_ok=True)
        _extract_tar(source, unpacked)
        return unpacked
    try:
        text = source.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SkillSourceError("来源不是技能目录、SKILL.md、ZIP/TAR，也不是可读文本") from exc
    _manifest(text)
    single = target / "single"
    single.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, single / "SKILL.md")
    return single


def collect_candidates(
    source: str,
    *,
    subpath: str = "",
    workdir: Path | None = None,
) -> list[SkillCandidate]:
    """把一个来源变成若干个待安装的技能。

    支持的来源：

    - `skillhub:<slug>`：我们自己的技能市场条目；
    - HTTP(S) 地址：直接文件、ZIP 或 TAR；
    - git 地址（`git+<url>` 或以 `.git` 结尾）与 GitHub 页面/tree/blob 地址。

    **不接受本地路径**：本服务跑在后端进程里，模型能指定路径就等于
    让服务器去读任意文件。

    返回的目录落在 `workdir` 里（默认临时目录），调用方负责清理。
    """
    raw = (source or "").strip()
    if not raw:
        raise SkillSourceError("来源不能为空")

    root = Path(workdir) if workdir is not None else Path(tempfile.mkdtemp(prefix="skill-source-"))
    root.mkdir(parents=True, exist_ok=True)

    if raw.startswith("skillhub:"):
        slug = raw.removeprefix("skillhub:").strip()
        from app.services.skills_catalog.skill_package import find_hub_entry

        entry = find_hub_entry(slug)
        if entry is None:
            raise SkillSourceError(f"市场里没有技能包 {slug}", status_code=404)
        summary = _validate_tree(entry.package_dir)
        return [
            SkillCandidate(
                name=summary["name"],
                description=summary["description"],
                root=entry.package_dir,
                files=summary["files"],
                bytes=summary["bytes"],
                source=f"hub:{entry.id}",
            )
        ]

    parsed = urlparse(raw.removeprefix("git+"))
    if parsed.scheme not in {"http", "https", "ssh", "git"}:
        raise SkillSourceError("来源既不是已知来源，也不支持的地址")

    github = _github_source(raw)
    if github is not None:
        repo_url, ref, github_subpath = github
        checkout = root / "repo"
        _clone(repo_url, checkout, ref=ref)
        source_root = _select_subpath(checkout, subpath or github_subpath)
        source_label = f"git:{repo_url}"
    elif raw.startswith("git+") or raw.endswith(".git"):
        checkout = root / "repo"
        _clone(raw.removeprefix("git+"), checkout)
        source_root = _select_subpath(checkout, subpath)
        source_label = f"git:{raw.removeprefix('git+')}"
    else:
        if parsed.scheme in {"http", "https"}:
            _assert_public_url(raw)
        downloaded = root / "download.bin"
        _download(raw, downloaded)
        source_root = _select_subpath(_materialize_file(downloaded, root), subpath)
        source_label = f"url:{raw}"

    candidates: list[SkillCandidate] = []
    slugs: set[str] = set()
    for skill_root in _skill_roots(source_root):
        summary = _validate_tree(skill_root)
        slug = _slug(summary["name"])
        if slug in slugs:
            raise SkillSourceError(f"来源里有重名的技能：{slug}")
        slugs.add(slug)
        candidates.append(
            SkillCandidate(
                name=slug,
                description=summary["description"],
                root=skill_root,
                files=summary["files"],
                bytes=summary["bytes"],
                source=source_label,
            )
        )
    return candidates


def _slug(value: str) -> str:
    """把技能名归一成 slug。"""
    normalized = re.sub(r"[^a-z0-9_-]+", "-", value.strip().lower()).strip("-_")
    if not _SLUG_RE.fullmatch(normalized):
        raise SkillSourceError(f"不合法的技能名：{value!r}")
    return normalized
