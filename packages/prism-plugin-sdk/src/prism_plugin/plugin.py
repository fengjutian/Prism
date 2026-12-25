"""Prism 插件 v3 的进程内 SDK。

宿主通过 stdin/stdout 与本进程收发按行分隔的 JSON-RPC 消息；SDK 读取
manifest.yaml 与组件描述文件，实例化工具/钩子类，然后把 ``invoke`` 请求路由到
对应实例。协议细节见 ``docs/features/tools/plugin-platform-v3.md``。
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import inspect
import json
import sys
import traceback
from pathlib import Path
from typing import Any

import yaml

PROTOCOL_VERSION = "prism.plugin/3"
API_VERSION = "prism.plugin/v3"
MANIFEST_FILENAME = "manifest.yaml"


class Tool:
    """工具组件基类。``invoke`` 的返回值会成为工具结果。"""

    def invoke(self, arguments: dict[str, Any], config: dict[str, Any], context: dict[str, Any]) -> Any:
        raise NotImplementedError


class Hook:
    """钩子组件基类。返回值是 ``{"ok": true}`` / ``deny`` / 改写字段。"""

    def handle(
        self,
        event: str,
        payload: dict[str, Any],
        config: dict[str, Any],
        context: dict[str, Any],
    ) -> Any:
        raise NotImplementedError


def _log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


class Plugin:
    """读取插件清单、加载组件并运行 stdin/stdout 消息循环。"""

    def __init__(self, root: str | Path | None = None) -> None:
        self.root = Path(root or Path.cwd()).resolve()
        self.manifest = self._load_manifest()
        self.plugin_id = str(self.manifest.get("id") or "")
        self.version = str(self.manifest.get("version") or "")
        self.tools = self._load_section("tools", Tool)
        self.hooks = self._load_section("hooks", Hook)

    def _load_manifest(self) -> dict[str, Any]:
        path = self.root / MANIFEST_FILENAME
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise RuntimeError(f"无法读取 {MANIFEST_FILENAME}：{exc}") from exc
        data = yaml.safe_load(raw)
        if not isinstance(data, dict):
            raise RuntimeError(f"{MANIFEST_FILENAME} 的根必须是对象")
        if data.get("apiVersion") != API_VERSION:
            raise RuntimeError(f"不支持的插件 apiVersion：{data.get('apiVersion')!r}")
        return data

    def _component_docs(self, section: str) -> list[dict[str, Any]]:
        components = self.manifest.get("components") or {}
        if not isinstance(components, dict):
            raise RuntimeError("manifest.components 必须是对象")
        items = components.get(section) or []
        if not isinstance(items, list):
            raise RuntimeError(f"manifest.components.{section} 必须是数组")
        docs: list[dict[str, Any]] = []
        for item in items:
            if isinstance(item, dict):
                docs.append(item)
                continue
            if not isinstance(item, str):
                raise RuntimeError(f"components.{section} 的每一项必须是路径或对象")
            path = (self.root / item).resolve()
            if not path.is_relative_to(self.root) or not path.is_file():
                raise RuntimeError(f"组件描述文件不合法：{item}")
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise RuntimeError(f"组件描述文件 {item} 的根必须是对象")
            docs.append(data)
        return docs

    def _load_class(self, entry: str, class_name: str, base: type) -> type:
        path = (self.root / entry).resolve()
        if not path.is_relative_to(self.root) or not path.is_file():
            raise RuntimeError(f"组件入口文件不合法：{entry}")
        module_name = f"_prism_plugin_{hashlib.sha1(str(path).encode()).hexdigest()[:12]}"
        spec = importlib.util.spec_from_file_location(module_name, path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"无法加载组件入口：{entry}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[module_name] = module
        spec.loader.exec_module(module)
        component_class = getattr(module, class_name, None)
        if not isinstance(component_class, type) or not issubclass(component_class, base):
            raise RuntimeError(f"组件类 {class_name} 不存在或不是 {base.__name__} 的子类")
        return component_class

    def _load_section(self, section: str, base: type) -> dict[str, Any]:
        instances: dict[str, Any] = {}
        for doc in self._component_docs(section):
            component_id = str(doc.get("id") or "")
            entry = str(doc.get("entry") or "")
            class_name = str(doc.get("class") or "")
            if not component_id or not entry or not class_name:
                raise RuntimeError(f"{section} 组件缺少 id/entry/class")
            if component_id in instances:
                raise RuntimeError(f"{section} 组件 id 重复：{component_id}")
            component_class = self._load_class(entry, class_name, base)
            instances[component_id] = component_class()
        return instances

    def _components(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = [{"type": "tool", "id": component_id} for component_id in self.tools]
        for component_id, instance in self.hooks.items():
            events = getattr(instance, "events", None)
            result.append({"type": "hook", "id": component_id, "events": list(events) if events else []})
        return result

    def _resolve(self, result: Any) -> Any:
        if inspect.isawaitable(result):
            return asyncio.run(result)
        return result

    def _invoke_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        component_id = str(params.get("id") or "")
        instance = self.tools.get(component_id)
        if instance is None:
            return {"ok": False, "error": f"工具组件不存在：{component_id}"}
        try:
            result = self._resolve(
                instance.invoke(
                    params.get("arguments") or {},
                    params.get("config") or {},
                    params.get("context") or {},
                )
            )
        except Exception as exc:  # noqa: BLE001 - 插件错误要转成协议响应，不能杀掉进程
            _log(traceback.format_exc())
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return {"ok": True, "result": result}

    def _invoke_hook(self, params: dict[str, Any]) -> dict[str, Any]:
        component_id = str(params.get("id") or "")
        instance = self.hooks.get(component_id)
        if instance is None:
            return {"ok": False, "error": f"钩子组件不存在：{component_id}"}
        try:
            result = self._resolve(
                instance.handle(
                    str(params.get("event") or ""),
                    params.get("payload") or {},
                    params.get("config") or {},
                    params.get("context") or {},
                )
            )
        except Exception as exc:  # noqa: BLE001
            _log(traceback.format_exc())
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        if not isinstance(result, dict):
            return {"ok": False, "error": "钩子必须返回对象"}
        return result

    def _dispatch(self, method: Any, params: dict[str, Any]) -> Any:
        if method == "initialize":
            return {
                "protocol": PROTOCOL_VERSION,
                "plugin": self.plugin_id,
                "version": self.version,
                "components": self._components(),
            }
        if method == "ping":
            return {"ok": True}
        if method == "invoke":
            component = str(params.get("component") or "")
            if component == "tool":
                return self._invoke_tool(params)
            if component == "hook":
                return self._invoke_hook(params)
            return {"ok": False, "error": f"未知组件类型：{component}"}
        if method == "shutdown":
            return {"ok": True}
        raise RuntimeError(f"未知方法：{method}")

    def _write(self, message: dict[str, Any]) -> None:
        sys.stdout.write(json.dumps(message, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    def run(self) -> None:
        # 协议固定 UTF-8：宿主可能把子进程放到任意代码页（Windows 默认 GBK）。
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(encoding="utf-8", errors="replace")
        for line in sys.stdin:
            text = line.strip()
            if not text:
                continue
            try:
                message = json.loads(text)
            except json.JSONDecodeError as exc:
                self._write(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": f"非法 JSON：{exc}"},
                    }
                )
                continue
            if not isinstance(message, dict):
                self._write(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32600, "message": "请求必须是对象"},
                    }
                )
                continue

            request_id = message.get("id")
            method = message.get("method")
            params = message.get("params")
            if not isinstance(params, dict):
                params = {}
            try:
                result = self._dispatch(method, params)
            except Exception as exc:  # noqa: BLE001
                _log(traceback.format_exc())
                if request_id is not None:
                    self._write(
                        {
                            "jsonrpc": "2.0",
                            "id": request_id,
                            "error": {"code": -32000, "message": str(exc)},
                        }
                    )
                continue

            if request_id is not None:
                self._write({"jsonrpc": "2.0", "id": request_id, "result": result})
            if method == "shutdown":
                break
