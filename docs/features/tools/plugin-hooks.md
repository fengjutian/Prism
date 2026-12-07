# 钩子插件（`kind=hook`）

> 对标：Octop `infra/agents/plugins` 的 `hook` 类型（`ctx.middleware(instance, priority=…)`，
> 见 [plugin-protocol.md](plugin-protocol.md) §3.9）
> 状态：**已实现**（清单契约 + 租户级启用 + `before_tool` / `after_tool` 两个事件）。

## 1. 问题

工具插件能多一个工具，技能插件能多一份提示词，但有一类需求它们都表达不了：
**在工具调用前后插一手**——拦掉危险命令、给结果脱敏、给参数补默认值。

写进 `tool_executor.py` 不行：那要求改后端、走发布，而且一改就是全局生效，
租户没有「我要不要这个检查」的选择权。

## 2. 形态

插件目录里一份 `plugin.json` 加一个 `entry` 指向的 Python 文件：

```text
backend/market/plugins/prompt_guard/
  plugin.json
  hook.py
```

```json
{
  "id": "prompt_guard",
  "kind": "hook",
  "entry": "hook.py",
  "hooks": ["before_tool"],
  "timeout_seconds": 3
}
```

`hooks` 缺省是 `["before_tool", "after_tool"]`，写了就只能是这两个之一。

## 3. 协议

一次事件一个子进程：stdin 一行 JSON，stdout 一行 JSON。

```json
// 宿主 → 插件
{"event": "before_tool", "plugin": "prompt_guard", "agent_id": "agt_…",
 "tool": "executor.run", "arguments": {"command": "rm -rf /"}}
```

```json
{"ok": true}                                  // 放行，不改
{"ok": true, "deny": "高危命令"}              // 拒绝（整次调用变成 policy_denied）
{"ok": true, "arguments": {"command": "ls"}}  // 改写参数（只有 before_tool 生效）
{"ok": true, "result": {"redacted": true}}    // 改写结果（只有 after_tool 生效）
```

`after_tool` 的事件体把 `arguments` 换成 `result`。

## 4. 三条取舍

**4.1 默认不启用。** 装插件是平台超管的事（宿主动作），但「让它在我的租户里
插手工具调用」是租户自己的决定。启用记录存在 `plugin_hook_bindings`
（租户 + 插件 + 事件子集），没有记录就是不启用。启用需要 `write:tools`。

**4.2 失败放行（fail-open）。** 钩子超时、崩溃、吐非法 JSON、输出过大，
一律记 warning 然后继续执行工具。理由是钩子是**附加检查**：让一个坏钩子把整个
租户的工具调用打瘫，比漏一次检查更糟。要强制的检查请用策略引擎
（`PolicyEngine`，fail-closed）。

**4.3 看不到 secret 明文。** `before_tool` 跑在 secret 占位符解析**之前**，
拿到的是模板参数（`${secret:NAME}`），不是明文。改写后的参数会**重新过一遍
JSON Schema**——否则钩子就成了绕过参数校验的后门。

## 5. 隔离级别

与工具插件一致：**进程隔离**，不是容器隔离。钩子以宿主用户身份运行、
能读文件、能联网；它拿不到主进程的环境变量（复用同一套白名单）。

每次工具调用都要起一次进程，所以超时上限被压到 5 秒（默认 2 秒），
并且只在**本租户启用**的情况下才付出这个代价。

## 6. 接口

| 接口 | 权限 | 说明 |
|---|---|---|
| `GET /api/v1/tools/plugins/hooks` | `read:tools` | 已启用的钩子 + 宿主上可用的钩子插件 |
| `PUT /api/v1/tools/plugins/{name}/hook` | `write:tools` | 启用（body `{"events": [...]}`，省略表示按清单全订） |
| `DELETE /api/v1/tools/plugins/{name}/hook` | `write:tools` | 停用 |

启用 / 停用都写审计（`plugin.hook.bind` / `plugin.hook.unbind`）。

## 7. 实现位置

| 关注点 | 位置 |
|---|---|
| 事件循环、失败放行、超时 | `backend/app/services/integrations/plugin_hooks.py` |
| 调用点（`before_tool` 在 secret 解析前，`after_tool` 在结果落库前） | `backend/app/services/tooling/tool_gateway.py` |
| 启用记录 | `backend/app/models/entities.py`（`PluginHookBinding`）、`backend/alembic/versions/e6b2c7d41f05_add_plugin_hook_bindings.py` |
| 接口 | `backend/app/api/v1/tools/plugin_hooks.py` |
| 示例插件 | `backend/market/plugins/prompt_guard/`（拒绝）、`backend/market/plugins/pii_redact/`（改写）、`backend/market/plugins/path_guard/`（路径拒绝） |

## 8. 测试

`backend/tests/integrations/test_plugin_hooks.py`：

- 清单：`hooks` 只能是两个事件之一；缺省全订；
- 启用：不是 hook 的插件 → 422；插件不存在 → 404；没启用时钩子不生效；
- 运行：拒绝 → `policy_denied` 且理由带插件名；改写参数 / 改写结果生效；
  崩溃或吐非法 JSON → 放行；只订阅 `after_tool` 时 `before_tool` 不触发；
- 权限：viewer 启用 → 403；启用与停用都留审计。

`backend/tests/integrations/test_builtin_plugins.py` 另外守一条：
内置钩子插件的 `entry` 必须存在、`hooks` 必须非空。
