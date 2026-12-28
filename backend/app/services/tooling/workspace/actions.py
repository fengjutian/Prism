"""Conversation tools for inspecting, previewing and checking an authorized project."""

import asyncio
import hashlib
import http.client
import json
import mimetypes
import secrets
import tempfile
import threading
from functools import partial
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from sqlalchemy import select

from app.core.config import settings
from app.core.errors import AppError, ErrorCode
from app.db.session import SessionLocal
from app.models.entities import Agent, ToolDefinition
from app.services.agents.collaboration.team_runtime import project_snapshot
from app.services.artifacts.service import CollectedArtifact, collect_from_workspace
from app.services.execution.executor_client import ExecutorClient
from app.services.execution.executor_policy import validate_image

_load_local_directory = partial(import_module, "app.services.tooling.workspace.local_directory")
_load_image = partial(import_module, "PIL.Image")
_load_imagechops = partial(import_module, "PIL.ImageChops")
_load_bundle = partial(import_module, "app.services.tooling.preview.bundle")
_load_managed = partial(import_module, "app.services.tooling.workspace.managed")


def schema(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


STRING = {"type": "string", "minLength": 1}
FILES = {"type": "array", "items": STRING, "minItems": 1, "maxItems": 128}
LINE = {"type": "integer", "minimum": 1}
READ = "local_directory.read_many"
START, STATUS, STOP = (f"workspace.preview.{action}" for action in ("start", "status", "stop"))
RUN = "workspace.run_script"
COMPARE = "browser.compare_screenshots"
BUNDLE = "workspace.preview.bundle"
DIAGNOSE = "workspace.preview.diagnose"
SMOKE = "workspace.smoke_test"
TRACE = "workspace.trace_style"
RESPONSIVE = "workspace.check_responsive"
LAYOUT = "workspace.compare_layout"
LINKS = "workspace.verify_links"
INTERACTION = "workspace.compare_interaction"
EXPLAIN_STOP = "run.explain_stop"
TIMELINE = "run.timeline"
RUN_COMPARE = "run.compare"
FRESHNESS = "workspace.preview_freshness"
REFRESH = "workspace.preview_refresh"
A11Y = "workspace.check_accessibility"
COMPARE_TOOLS = "run.compare_tools"
DIRECTORY_ACTIONS = {
    READ,
    START,
    STATUS,
    STOP,
    RUN,
    BUNDLE,
    DIAGNOSE,
    SMOKE,
    TRACE,
    RESPONSIVE,
    LAYOUT,
    LINKS,
    INTERACTION,
    FRESHNESS,
    REFRESH,
    A11Y,
}
VIEW_SIZE = {"type": "integer", "minimum": 240, "maximum": 3840}
LAYOUT_REFERENCE = schema(
    {
        **{key: {"type": "number"} for key in ("x", "y", "width", "height")},
        "styles": {"type": "object", "additionalProperties": {"type": "string"}},
        "viewport": schema({"width": VIEW_SIZE, "height": VIEW_SIZE}, ["width", "height"]),
        "scroll": schema({"x": {"type": "number"}, "y": {"type": "number"}}, ["x", "y"]),
    },
    ["x", "y", "width", "height", "viewport"],
)
TOOLS = {
    COMPARE_TOOLS: (
        "比较同一会话两次运行最后一次模型请求的直接工具与待搜索工具。",
        schema({"before": STRING, "after": STRING}, ["before", "after"]),
    ),
    REFRESH: ("重新收集当前预览入口的依赖并原址刷新，失败时保留旧快照。", schema({})),
    A11Y: (
        "检查预览页面按钮的可访问名称与 Tab 顺序。可指定 opener 和 dialog 选择器测试弹窗焦点及 Esc。",
        schema({"opener": STRING, "dialog": STRING}),
    ),
    TIMELINE: ("查看本会话一次运行的工具调用耗时与重复读取。默认检查上一轮。", schema({"run_id": STRING})),
    RUN_COMPARE: (
        "比较本会话两次运行的耗时、调用次数、重复读取和首次不同的调用。",
        schema({"before": STRING, "after": STRING}, ["before", "after"]),
    ),
    FRESHNESS: ("对比当前预览快照与授权项目文件，报告已变更、删除及未进入快照的依赖。", schema({})),
    EXPLAIN_STOP: (
        "解释当前会话中指定运行的停止原因。省略 run_id 则检查上一次运行。",
        schema({"run_id": {"type": "string", "minLength": 1, "maxLength": 40}}),
    ),
    INTERACTION: (
        "在本地预览重放点击或 Esc，并与原站观察到的可见性或焦点逐步比较。observe 步骤可检查初始状态。",
        schema(
            {
                "steps": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 8,
                    "items": schema(
                        {
                            "action": {"enum": ["observe", "click", "escape"]},
                            "target": STRING,
                            "selector": STRING,
                            "state": {"enum": ["visible", "hidden", "focused"]},
                        },
                        ["action", "selector", "state"],
                    ),
                }
            },
            ["steps"],
        ),
    ),
    "desktop.backend_status": (
        "查看当前 Agent Core 的进程 ID、启动时间、版本、提交和本地目录配置状态。",
        schema({}),
    ),
    LAYOUT: (
        "比较预览中的元素与 browser.capture_layout 返回的参考布局。差值为预览值减参考值。",
        schema({"selector": STRING, "reference": LAYOUT_REFERENCE}, ["selector", "reference"]),
    ),
    LINKS: ("检查当前预览入口页面的站内链接、页内锚点和静态资源引用。", schema({})),
    TRACE: (
        "追踪预览中一个 CSS 选择器对应元素的指定属性，返回计算值、直接匹配的声明和源码位置。",
        schema(
            {
                "selector": STRING,
                "property": STRING,
                "width": {"type": "integer", "minimum": 240, "maximum": 3840},
                "height": {"type": "integer", "minimum": 240, "maximum": 3840},
            },
            ["selector", "property"],
        ),
    ),
    RESPONSIVE: ("对手机、平板、桌面视口分别检查横向溢出并保存截图。", schema({})),
    BUNDLE: ("从 HTML 入口递归收集静态依赖并报告缺项。", schema({"entry": STRING}, ["entry"])),
    DIAGNOSE: ("在独立浏览器中诊断当前静态预览的 HTTP 错误、JS 异常和可见元素。", schema({})),
    SMOKE: (
        "在当前预览上依序填写、点击或断言元素可见。selector 为 CSS 选择器；返回步骤结果和截图。",
        schema(
            {
                "steps": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 10,
                    "items": schema(
                        {
                            "action": {"type": "string", "enum": ["fill", "click", "visible"]},
                            "selector": STRING,
                            "value": {"type": "string"},
                        },
                        ["action", "selector"],
                    ),
                }
            },
            ["steps"],
        ),
    ),
    READ: (
        "批量读取文本。行号从 1 开始，end_line 包含在内；共返回最多 24000 字符。",
        schema(
            {
                "files": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 32,
                    "items": schema({"path": STRING, "start_line": LINE, "end_line": LINE}, ["path"]),
                }
            },
            ["files"],
        ),
    ),
    START: (
        "预览选定的静态文件快照。files 包含 HTML 入口和所需 CSS、JS、图片；十分钟后自动关闭。",
        schema({"files": FILES, "entry": STRING}, ["entry"]),
    ),
    STATUS: ("查看当前 Agent 的静态预览入口和服务状态。", schema({})),
    STOP: ("关闭当前 Agent 的静态预览。", schema({})),
    RUN: (
        "在离线执行器里运行所选项目文件的 npm 脚本。镜像需包含 npm 和项目依赖。",
        schema(
            {"files": FILES, "script": {"enum": ["build", "test", "check"], "type": "string"}}, ["files", "script"]
        ),
    ),
    COMPARE: (
        "比较同尺寸 PNG 原站与复刻截图。可选 baseline_repeat 为同一原站同一视口稍后再次截图，"
        "仅用于检测动态像素。返回原始差异图、容差后差异率、动态比例和是否通过。",
        schema({"before": STRING, "after": STRING, "baseline_repeat": STRING}, ["before", "after"]),
    ),
}


def register(db, names):
    for name in sorted(names):
        existing = db.scalar(select(ToolDefinition).where(ToolDefinition.name == name))
        if existing:
            if (
                name == COMPARE
                and existing.execution_type == "builtin"
                and existing.input_schema == schema({"before": STRING, "after": STRING}, ["before", "after"])
            ):
                existing.description, existing.input_schema = TOOLS[COMPARE]
            if (
                name == START
                and existing.execution_type == "builtin"
                and existing.input_schema == schema({"files": FILES, "entry": STRING}, ["files", "entry"])
            ):
                existing.input_schema = TOOLS[START][1]
            continue
        description, input_schema = TOOLS[name]
        db.add(
            ToolDefinition(
                name=name,
                description=description,
                input_schema=input_schema,
                execution_type="builtin",
                enabled=True,
                read_only=name
                in {
                    READ,
                    STATUS,
                    COMPARE,
                    BUNDLE,
                    DIAGNOSE,
                    TRACE,
                    RESPONSIVE,
                    LAYOUT,
                    LINKS,
                    "desktop.backend_status",
                    EXPLAIN_STOP,
                    TIMELINE,
                    RUN_COMPARE,
                    FRESHNESS,
                    A11Y,
                    COMPARE_TOOLS,
                },
                timeout_seconds=60,
            )
        )
    db.flush()


def invalid(message):
    return AppError(ErrorCode.TOOL_ARGUMENTS_INVALID, message, status_code=422)


def snapshot(files, grant_key):
    _read_local_bytes = _load_local_directory()._read_local_bytes

    result = {}
    total = 0
    for name in files:
        _, _, data = _read_local_bytes({"path": name}, grant_key=grant_key)
        total += len(data)
        if total > 32 * 1024 * 1024:
            raise invalid("所选文件超过 32 MiB")
        result[name] = data
    return result


def read_many(arguments, grant_key):
    read_local_file = _load_local_directory().read_local_file

    remaining = 24000
    result = []
    for item in arguments["files"]:
        start, end = item.get("start_line", 1), item.get("end_line")
        if end is not None and end < start:
            raise invalid("结束行必须大于等于起始行")
        lines = read_local_file({"path": item["path"]}, grant_key=grant_key)["text"].splitlines(keepends=True)
        content = "".join(lines[start - 1 : end])
        result.append({"path": item["path"], "text": content[:remaining], "truncated": len(content) > remaining})
        remaining -= min(remaining, len(content))
    return {"files": result}


_lock = threading.RLock()
_previews: dict[str, tuple[Any, ...]] = {}


def preview_authorized(owner, grant_key):
    local_directory_grant_key = _load_local_directory().local_directory_grant_key

    if local_directory_grant_key(owner) != grant_key:
        return False
    with SessionLocal() as db:
        agent = db.get(Agent, owner)
        return bool(
            agent
            and agent.local_directory_access in {"read", "edit"}
            and agent.local_directory_grant_key == grant_key
        )


def preview(name, arguments, owner, grant_key):
    if name == FRESHNESS:
        bundle = _load_bundle().bundle
        _read_local_bytes = _load_local_directory()._read_local_bytes

        with _lock:
            active = _previews.get(owner)
        if not active or active[3] != grant_key or not preview_authorized(owner, grant_key):
            return {"running": False}
        _, _, _, _, entry, files = active[:6]
        changed, deleted, unreadable = [], [], []
        for path, original in files.items():
            try:
                current = _read_local_bytes({"path": path}, grant_key=grant_key)[2]
            except AppError as exc:
                (deleted if isinstance(exc.__cause__, FileNotFoundError) else unreadable).append(path)
                continue
            if original != current:
                changed.append(path)
        deps = bundle(entry, grant_key) if entry not in deleted + unreadable else {}
        added = sorted(set(deps.get("files", [])) - files.keys())
        missing = deps.get("missing_or_unreadable", [])
        return {
            "running": True,
            "fresh": not any((changed, deleted, unreadable, added, missing)),
            "modified": changed,
            "deleted": deleted,
            "unreadable": unreadable,
            "dependencies_outside_snapshot": added,
            "missing_dependencies": missing,
        }
    with _lock:
        old = _previews.get(owner)
        if name == REFRESH:
            bundle = _load_bundle().bundle

            if not old or old[3] != grant_key or not preview_authorized(owner, grant_key):
                raise invalid("请先在当前授权目录启动预览")
            server, timer, url, _, entry, _, explicit = old
            deps = bundle(entry, grant_key)
            if deps["missing_or_unreadable"]:
                raise invalid("以下依赖无法读取：" + "、".join(deps["missing_or_unreadable"]))
            updated = snapshot(dict.fromkeys([*explicit, *deps["files"]]), grant_key)
            server.snapshot = updated
            _previews[owner] = server, timer, url, grant_key, entry, updated, explicit
            return {"running": True, "url": url, "file_count": len(updated)}
        if name == STATUS:
            if not old:
                return {"running": False}
            server, _, url = old[:3]
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            try:
                conn.request("HEAD", urlsplit(url).path)
                status = conn.getresponse().status
                return {"running": True, "ready": status == 200, "http_status": status, "url": url}
            except OSError as exc:
                return {"running": False, "ready": False, "error": str(exc)}
            finally:
                conn.close()
        if name == START:
            entry = arguments["entry"]
            bundle = _load_bundle().bundle

            paths = arguments.get("files") or bundle(entry, grant_key)["files"]
            files = snapshot(paths, grant_key)
            if entry not in files or Path(entry).suffix.lower() not in {".html", ".htm"}:
                raise invalid("请选择文件列表中的 HTML 入口")
        if old:
            server, timer = _previews.pop(owner)[:2]
            timer.cancel()
            server.shutdown()
            server.server_close()
        if name == STOP:
            return {"running": False}
        prefix = "/" + secrets.token_urlsafe(24) + "/"

        class Handler(BaseHTTPRequestHandler):
            def do_HEAD(self):
                self.do_GET()

            def do_GET(self):
                files = self.server.snapshot
                path = unquote(urlsplit(self.path).path)
                if path.startswith(prefix):
                    key = path[len(prefix) :]
                elif self.headers.get("Referer", "").startswith(
                    f"http://127.0.0.1:{self.server.server_port}{prefix}"
                ):
                    self.send_response(302)
                    self.send_header("Location", prefix + quote(path.lstrip("/")))
                    self.end_headers()
                    return
                else:
                    self.send_error(404)
                    return
                if key not in files or not preview_authorized(owner, grant_key):
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", mimetypes.guess_type(key)[0] or "application/octet-stream")
                self.send_header("Content-Length", str(len(files[key])))
                self.send_header("Referrer-Policy", "same-origin")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(files[key])

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.snapshot = files
        url = f"http://127.0.0.1:{server.server_port}{prefix}{quote(entry)}"

        def expire():
            with _lock:
                if owner in _previews and _previews[owner][0] is server:
                    preview(STOP, {}, owner, grant_key)

        timer = threading.Timer(600, expire)
        timer.daemon = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        _previews[owner] = server, timer, url, grant_key, entry, files, tuple(arguments.get("files") or ())
        timer.start()
        return {"running": True, "url": url}


async def run_script(arguments, grant_key):
    for name in arguments["files"]:
        if ":" in name or "\\" in name or any(part.strip() in {"", ".", ".."} for part in name.split("/")):
            raise invalid("脚本文件必须使用项目内相对路径")
    files = snapshot(arguments["files"], grant_key)
    return await run_snapshot(files, arguments["script"])


async def run_snapshot(files: dict[str, bytes], script: str, *, output: str | None = None, persistent=False):
    if script not in {"build", "check", "test"}:
        raise invalid("不支持的脚本")
    try:
        scripts = json.loads(files["package.json"])["scripts"]
        if not isinstance(scripts, dict) or not isinstance(scripts.get(script), str):
            raise ValueError
    except (ValueError, KeyError, TypeError) as exc:
        raise invalid("所选 package.json 中没有该脚本") from exc
    with tempfile.TemporaryDirectory(dir=settings.executor_workdir or None) as temp:
        root = Path(temp).resolve(strict=True)
        for name, data in files.items():
            dest = root / "project" / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        run = await ExecutorClient().run(
            tool_name=RUN,
            runtime="shell",
            image=validate_image(settings.executor_node_image),
            command=f"cd /workspace/project && npm run {script}",
            timeout_seconds=min(60, settings.executor_timeout_seconds),
            workspace_dir=root,
            require_offline=True,
        )
        result: dict[str, str | int | None | bytes] = {
            "status": run.status,
            "exit_code": run.exit_code,
            "stdout": run.stdout,
            "stderr": run.stderr,
        }
        if persistent and run.status == "succeeded" and run.exit_code == 0:
            result["_project"] = await asyncio.to_thread(project_snapshot, root / "project")
        if output and run.status == "succeeded" and run.exit_code == 0:
            LIMIT = _load_managed().LIMIT
            _path = _load_managed()._path

            expected = root / "output" / _path(output)
            manifest = [item for item in run.artifacts if item.path == output and 0 <= item.size <= LIMIT]
            try:
                if (
                    not manifest
                    or expected.resolve(strict=True) != expected.absolute()
                    or expected.stat().st_nlink != 1
                ):
                    raise ValueError
                collected = collect_from_workspace(root, manifest)
                if not collected:
                    raise ValueError
                result["_output_bytes"] = collected[0].source.read_bytes()
            except (OSError, ValueError, RuntimeError) as exc:
                raise invalid("没有找到可安全回写的指定输出文件，请检查 /workspace/output 和文件大小") from exc
        return result


def compare(arguments, store, invocation_id, run_id):
    Image = _load_image()
    ImageChops = _load_imagechops()

    images = []
    keys = ["before", "after"]
    if arguments.get("baseline_repeat"):
        if arguments["baseline_repeat"] in (arguments["before"], arguments["after"]):
            raise invalid("动态检测需要独立的原站截图")
        keys.append("baseline_repeat")
    for key in keys:
        path = store.resolve_input(arguments[key])
        if path is None:
            raise invalid("截图产物不可访问")
        with Image.open(path, formats=["PNG"]) as image:
            if image.width * image.height > 12_000_000:
                raise invalid("截图过大")
            images.append(image.convert("RGB"))
    if any(image.size != images[0].size for image in images[1:]):
        raise invalid("请使用相同视口尺寸的截图")

    def peak(image):
        red, green, blue = image.split()
        return ImageChops.lighter(ImageChops.lighter(red, green), blue)

    diff = ImageChops.difference(images[0], images[1])
    pixels = diff.width * diff.height
    delta = peak(diff)
    changed = pixels - delta.histogram()[0]
    tolerance = settings.screenshot_channel_tolerance
    dynamic = 0
    if len(images) == 3:
        motion = peak(ImageChops.difference(images[0], images[2]))
        mask = motion.point([255 if value > tolerance else 0 for value in range(256)])
        dynamic = mask.histogram()[255]
        delta.paste(0, mask=mask)
    stable = pixels - dynamic
    ratio = sum(delta.histogram()[tolerance + 1 :]) / stable if stable else 1.0
    excessive = dynamic / pixels > settings.screenshot_dynamic_limit
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "difference.png"
        diff.save(path)
        data = path.read_bytes()
        rows = store.persist(
            invocation_id=invocation_id,
            run_id=run_id,
            tool_name=COMPARE,
            artifacts=[
                CollectedArtifact(
                    source=path, relative_path=path.name, size=len(data), sha256=hashlib.sha256(data).hexdigest()
                )
            ],
        )
        if not rows:
            raise invalid("差异图未能保存")
        return {
            "artifact_id": rows[0].id,
            "changed_ratio": changed / pixels,
            "stable_changed_ratio": ratio,
            "dynamic_ratio": dynamic / pixels,
            "channel_tolerance": tolerance,
            "changed_limit": settings.screenshot_changed_limit,
            "dynamic_limit": settings.screenshot_dynamic_limit,
            "excessive_motion": excessive,
            "within_tolerance": not excessive and ratio <= settings.screenshot_changed_limit,
        }
