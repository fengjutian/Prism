# 工作流表达式增强与沙箱脚本节点

> 状态：已实现。对标清单「表达式增强 + 沙箱脚本节点」。
> 代码：`packages/workflow-dsl/src/prism_workflow_dsl/__init__.py`（表达式）、`workflows/nodes.py`（script 节点）、
> `workflows/graph.py`（审批后重跑）。

## 1. 问题

原来工作流的条件只能做比较、布尔与四则运算，节点只有六种。真实流程里
到处需要「把 JSON 重排一下、拼个字符串、过滤数组、算个合计」，只能硬塞一个
Agent 让模型做——贵、慢、不确定。

另一些逻辑（解析特定格式、调用 Python 库）根本无法用声明式节点表达。
但直接在后端 `eval` 一段用户代码，等于把整个进程交给流程作者。

## 2. 两层方案

| 层 | 能力 | 保证 |
|---|---|---|
| **表达式** | 白名单纯函数、字段/下标、三元、集合字面量 | 必定停机；AST 白名单；不碰 IO |
| **script 节点** | 任意 Python | 隔离执行器；资源上限；默认审批 |

### 2.1 表达式

语法沿用原来的 `{{...}}`，同时允许裸变量：

```json
{"kind":"branch",
 "when":"len(items) > 3 and result.answer.contains('退款') and env in ['prod','staging']"}

{"kind":"noop",
 "input":{"summary":"{{user.name}}（{{len(items)}} 项）",
          "first":"{{items[0].id}}",
          "dept":"{{upper(trim(user.dept))}}"}}
```

**白名单函数**

`len` / `contains` / `startsWith` / `endsWith` / `lower` / `upper` / `trim` /
`slice` / `join` / `split` / `int` / `float` / `str` / `abs` / `min` / `max` / `sum`

**方法式调用**（只允许这些）

`.contains` / `.startsWith` / `.endsWith` / `.lower` / `.upper` / `.trim` /
`.split` / `.join` / `.get` / `.keys` / `.values`

**访问形式**

- 变量：`input.count`、`nodes.fetch.text`、`fetch.text`（简写）、`item`、`index`
- 下标：`items[0]`、`obj['k']`、`items.0`（兼容历史写法）
- 字段：`result.answer`（对 JSON 等价于取键）
- 三元：`'high' if score > 80 else 'low'`

**明确不支持**：循环/推导式、lambda、赋值、函数定义、导入、关键字参数、
私有属性。这些请求会得到 422 与具体原因。

### 2.2 script 节点

```json
{
  "id": "shape",
  "kind": "script",
  "runtime": "python",
  "timeout_seconds": 10,
  "input": {"nums": "{{input.nums}}"},
  "code": "print(json.dumps({'total': sum(data['nums'])}))"
}
```

执行链路：

```
上游 scope → JSON（data / scope 两个变量）→ Rust Executor
          → Docker/gVisor 里的 python -c
          → stdout(JSON) → 节点 output
```

- `data` 是解析后的 `input`；`scope` 是整张工作流作用域（只读副本）。
- stdout **必须是一个 JSON 值**；对象直接成为 output，其它值包成
  `{"result": ...}`。
- 空 stdout 视为 `{}`。
- 输出被截断、非 JSON、进程非 0 退出，都会让节点失败并带上 stderr 尾部。

**安全边界**

| 约束 | 值 |
|---|---|
| 执行位置 | 隔离执行器（Docker / gVisor），**不在后端进程内** |
| 资源 | CPU / 内存 / PID / 墙钟 / 输出大小全部复用 `EXECUTOR_*` |
| 网络 | 默认禁；要出网必须走 `EXECUTOR_NETWORK_MODE=allowlist` |
| 密钥 | 不注入环境变量；需要凭据请走工具/Secret 绑定 |
| 审批 | 默认 `WORKFLOW_SCRIPT_REQUIRE_APPROVAL=true`，批准后才执行 |
| 总开关 | `WORKFLOW_SCRIPT_NODE_ENABLED`，默认关闭；关闭时运行失败 `script_disabled` |
| 审计 | 只记节点 id / 代码长度 / 运行时，不记代码正文 |

**审批语义**：script 节点与 `approval` 节点不同——后者批准即「这个节点算完成」，
前者是「先批准、再真正执行」。所以 `approve()` 对 script 节点只把节点 id 写进
`payload.approved_nodes`，不写 `node_state`，随后重新选中该节点执行一次。

## 3. 配置

| 环境变量 | 默认 | 说明 |
|---|---|---|
| `WORKFLOW_SCRIPT_NODE_ENABLED` | `false` | 脚本节点总开关 |
| `WORKFLOW_SCRIPT_REQUIRE_APPROVAL` | `true` | 执行前是否要人工批准 |
| `WORKFLOW_SCRIPT_TIMEOUT_SECONDS` | `10` | 节点未写 timeout 时的默认值 |
| `WORKFLOW_SCRIPT_IMAGE` | 空 | 留空用 `EXECUTOR_IMAGE` |
| `WORKFLOW_SCRIPT_MAX_INPUT_BYTES` | `262144` | input+scope 序列化上限 |

## 4. 边界（明确不做）

- **只支持 Python**；JS / 其它运行时以后再加。
- **不做脚本包市场 / 跨流程复用**：代码先内联在节点里。
- **脚本不能读写数据库、不能拿平台密钥**：它只拿输入、吐输出。
- **表达式永远不做循环与递归**：保持可判定，复杂逻辑用 script 节点。
- **不做浏览器端执行**：前端只负责编辑 JSON。

## 5. 验证

- `packages/workflow-dsl/tests/test_expressions.py`：函数/方法/下标/三元、模板内表达式、
  旧语法兼容、危险写法（`__import__` / `open` / 推导式 / lambda / 私有属性）被拒。
- `backend/tests/workflows/test_workflow_script.py`：默认关闭、审批后重跑、拒绝不执行、
  免审批直跑、非对象 JSON 包装、非 JSON 输出失败、stderr 透出、定义校验。
- 原有 `test_workflow_dsl.py` 集成用例全部通过（含 `.0` 历史路径兼容）；纯 DSL 用例已迁到
  `packages/workflow-dsl/tests/`。
