# prism-plugin-sdk

Prism 插件 v3 的 Python SDK。插件包里的 `main.py` 只需要：

```python
from prism_plugin import Plugin

if __name__ == "__main__":
    Plugin().run()
```

SDK 会读取插件根目录的 `manifest.yaml`，按 `components` 里的描述文件加载工具和
钩子类，然后在 stdin/stdout 上跑 JSON-RPC 消息循环。

## 组件

```python
from prism_plugin import Tool


class CityWeatherTool(Tool):
    def invoke(self, arguments, config, context):
        return {"city": arguments["city"], "temperature": 21}
```

```python
from prism_plugin import Hook


class GuardHook(Hook):
    def handle(self, event, payload, config, context):
        if "rm -rf" in str(payload.get("arguments", "")):
            return {"ok": True, "deny": "高危命令"}
        return {"ok": True}
```

工具/钩子方法也可以是 `async def`。SDK 在一个进程里顺序处理请求；日志请写
stderr，stdout 保留给协议消息。

## 协议

- `initialize`：返回插件的组件清单与协议版本。
- `invoke`：`{"component": "tool"|"hook", "id": "...", ...}`；工具读 `arguments`，
  钩子读 `event` 与 `payload`；两者都带 `config` 与 `context`。
- `shutdown`：回复后退出。

一次调用的结果形如 `{"ok": true, "result": ...}` 或
`{"ok": false, "error": "..."}`。

## 本地测试

```bash
cd packages/prism-plugin-sdk
python -m pytest
```
