# 渐进式工具加载（tool_search + deferred schema）

> 对标：octop-harness 1.0.14 的 `middleware/tool_search.py`（391 行）、
> `middleware/decision.py`（1561 行）、`decision/`（391 行）。Octop 的 `pyproject.toml`
> 锁 `octop-harness>=1.0.14`。
> 状态：**🚧 P0 已实现（默认关闭）** —— 开关 `TOOL_SEARCH_ENABLED`；
> 词法检索 + deferred 引用 + 运行内加载都已落地；决策模型打分与 embedding 在 P1/P2。
> 目标版本 V1.4
> 关联：[tool-catalog.md](tool-catalog.md)（按场景打包工具）、
> [mcp-servers.md](mcp-servers.md)、[connectors.md](../integrations/connectors.md)、
> [../models/ai-gateway.md](../models/ai-gateway.md)（P1 的决策模型复用同一批上游）

## 1. 问题

每一轮请求都会把**全部工具的完整 JSON Schema** 放进 `tools`。三个来源让工具数只会涨：

| 来源 | 现状 |
|---|---|
| 内建工具 | 37 个（`docs/features/tools/tool-inventory.md`） |
| MCP 服务器 | 平台超管每装一个就是一组工具（一个 GitHub MCP 通常 20–40 个） |
| 插件 | 每个插件若干工具 |
| **连接器** | 每条连接一个厂商，GitHub / Notion / Linear 各自几十个 |

代价有三层：

1. **token**：一个 800 字符的 schema × 60 个 ≈ 48k 字符 ≈ 15k token（按 3.2 chars/token），
   每轮重复发送；
2. **误选**：工具越多，模型越容易挑错；
3. **延迟**：请求体变大，首 token 变慢。

## 2. 现状（已核实）

| 事实 | 位置 | 含义 |
|---|---|---|
| 工具全量注入 | `backend/app/services/agents/runtime/agent_runtime.py:657` `_available_tool_specs` | 先过 policy、再过 `agent.tool_names`，然后**全部**进 `tool_specs` |
| 只有模式过滤 | `conversation_modes.filter_tool_specs` | ask / plan 收窄到只读；没有相关性筛选 |
| 被裁数量只记日志 | `agent_runtime.py:684` `hidden_tools=` | 有度量、没有动作 |
| **运行中加 spec 已有先例** | `agent_runtime.py:1319` `_expose_artifact_read()` | 往 `state.tool_specs` 追加一条 spec、下一轮就能调用——这正是 `tool_search` 需要的机制 |
| 已有测量函数 | `measure_tool_specs(state.tool_specs)`（`:741`） | 能按字符度量，验收可直接复用 |
| 执行按名字走网关 | `services/tooling/core/gateway.py` | 工具是否可调由网关判，**不依赖模型是否看得到 schema** |

## 3. 根因

不是「工具太多」，是缺了三层结构：

1. **没有「目录 / 正文」分层**：要么给完整 schema，要么完全不给；
2. **没有按本轮相关性筛**：用户问「今天几号」，也要背 60 个工具的 schema；
3. **没把前缀缓存当约束**：动态内容（本轮技能、记忆、知识）如果拼进 system prompt，
   上游的前缀缓存整段失效——harness 为此专门写了 `turn_note`（把本轮追加物放在
   user message **之后**）。

## 4. 方案

### 4.1 三层工具列表

```text
core（首轮选中）           → 完整 schema
deferred（其余）           → 保留在运行内目录，仅在字符预算允许时展示少量简短引用
tool_search（固定 schema） → 唯一的加载入口
```

默认关闭。后端设置 `TOOL_SEARCH_ENABLED=true` 并重启后，初始加载受 `TOOL_SEARCH_MIN_TOOLS` 和 `TOOL_SEARCH_MIN_CHARS` 控制。数量和字符均未超限时保留原始请求。单项设为非正数表示不限制该项。目录探测、权限说明等必要工具和检索入口可以超出预算。引用数量最多为 `TOOL_SEARCH_TOP_K`，上限为 10。预算只控制首次加载，不会驱逐后续已加载的定义。

### 4.2 `tool_search` 契约

```jsonc
// 入参
{"query": "创建 issue", "limit": 5}
// 出参
{"tools": [{"name": "conn-xxx-github.create_issue", "description": "…", "parameters": {…}}],
 "loaded": ["conn-xxx-github.create_issue"], "matched": true}
```

副作用：命中的工具 append 进 `state.tool_specs` / `state.tool_names`
（**照抄 `_expose_artifact_read` 的写法**），本轮后续模型请求即可调用。

### 4.3 打分：P0 只做词法

- 语料 = 工具名（权重 3）+ 描述（权重 1）；
- 分词：拉丁词 ≥2 字符、CJK 按单字（与 `decision/select.py` 同口径）；
- 排序取 top-k（默认 5），同分按注册表顺序（稳定）。
- **不做 embedding**：P2 再说；P0 要的是「能用、可解释、无外部依赖」。

### 4.4 触发条件

```text
TOOL_SEARCH_ENABLED=true
且（len(tool_specs) > TOOL_SEARCH_MIN_TOOLS(=24)
    或 measure_tool_specs(...) > TOOL_SEARCH_MIN_CHARS(=24000)）
```

否则**完全走旧路径**。阈值可运维调整（运行时配置）。

### 4.5 与既有过滤的顺序

```text
policy 放行 → agent.tool_names 绑定 → 会话模式（只读）→ 再分 core / deferred
```

deferred **不放宽任何权限**：它只是「模型暂时看不到 schema」，能不能调仍然由
`tool_gateway` 判（policy / HITL / 配额全不变）。这是本方案的安全底线。

### 4.6 前缀缓存

- core 的顺序取注册表序（稳定），deferred 与 `tool_search` 追加在末尾；
- `tool_search` 的 schema 固定，不随本轮变化；
- 本轮动态内容（记忆、技能提示、知识块）不进 system prompt，走「用户消息之后」的位置
  ——这一条独立于本方案，但对缓存命中同样重要。

### 4.7 观测（P0 已落地口径）

- 结构化日志 `tools deferred`：`{core_tools, deferred_tools, chars_before, chars_after}`；
- 分层时 `tools.window` 记录本次向模型提供的条目数（含引用）、待加载总数和是否恢复。两项数量存在交集。实际每轮请求以 `model.request` 为准。
- 运行事件 `tools.loaded` 包含 `iteration, query, matched, loaded, loaded_names, remaining`，查询截到 200 字符。
- 审批暂停及任务检查点只为加载状态保存完整定义对应的工具名。恢复时重新计算可用目录，使用最新定义恢复仍可用的工具，移除检查点元数据。旧检查点按初始规则选取。
- `tool_search` **不写审计**：它只改本轮工具列表，不碰外部系统、不花 token 配额；
  真正要审计的是被加载工具之后的调用，那一条照常走网关。P1 若要补，加在 `tools.loaded` 上即可。

### 4.8 开关

`TOOL_SEARCH_ENABLED` 默认 **false**（仓库约定：新能力默认关、关闭时零影响）。

## 5. 边界（明确不做）

- **不做 provider-native tool search**：OpenAI / Anthropic 各自有私有格式，绑死上游；
  我们要的是「换上游仍成立」。
- **不做 embedding 检索**（P2 再评估）。
- **不改工具执行链**：不新增执行后端、不绕过 policy / 审批 / 配额。
- **不对小工具集启用**：≤ 阈值时多一次往返只会更慢。

## 6. 验收

- 关闭开关：请求体与现在**逐字节相同**（对比 `measure_tool_specs` 与序列化后的 tools 列表）；
- 60 个工具 + 阈值 24：首轮请求里完整 schema 恰好 24 个 + `tool_search`，其余只有名字；
- 模型调用 `tool_search` 后，**同一轮**能调用被加载的工具（tool_calls 链路）；
- 未放行的工具即使被 `tool_search` 命中，也不会出现在返回里（policy 优先）；
- 字符数下降 ≥ 50%（用 `measure_tool_specs` 断言），且工具选择正确率不降（用现有评测套件跑一遍）。

## 7. 分期

| 期 | 内容 | 前置 | 状态 |
|---|---|---|---|
| P0 | 词法打分 + deferred 列表 + `tool_search` + 开关 + 观测 | 无 | ✅ 已实现（默认关） |
| P1 | 决策模型打分（复用 AI 网关上游，超时 5s、失败回退词法） | P0 + 网关可用 | 📋 |
| P2 | embedding 检索、按会话缓存已加载集合 | P1 | 📋 |

## 8. 实现位置

| 关注点 | 位置 |
|---|---|
| 分词 / 打分 / 分层 / 检索（纯函数） | `backend/app/services/tooling/core/search.py` |
| 运行前分流与运行内加载 | `backend/app/services/agents/runtime/agent_runtime.py`（`_apply_tool_search` / `_load_deferred` / `_run_tool_search`） |
| 开关与阈值 | `backend/app/core/config.py`（`tool_search_*`） |
| 测试 | `backend/tests/tooling/test_tool_search.py` |

两个实现细节：

1. **`tool_search` 不走工具网关**：它在 `_run_tool` 里被直接拦截，只改 `state.tool_specs`；
   被它加载出来的工具下一次调用照常过网关（policy / 配额 / 审批一个都不少）。
2. **绑定与首轮展示分开处理**。运行时从已通过检查的工具中按必要工具、用户明确点名、词法相关度、绑定优先级及原始顺序选取。没有展示引用的工具仍可通过 `tool_search` 加载。
