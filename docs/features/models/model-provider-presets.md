# 模型提供商预设 + Anthropic 适配 + 目录库能力存储

> 状态：**已实现**——预设清单、Anthropic 适配器、目录库能力存储、只读端点与
> 前端能力编辑区都已落地（前端预设改读 `GET /api/v1/models/presets`，读失败回落旧清单）。
> 施工图：[gap-closing-plan.md](../planning/gap-closing-plan.md) §2.1 / §2.2
> 起点：[model-discovery.md](model-discovery.md)、[model-reasoning.md](model-reasoning.md)
>
> **代码位置**：
> `backend/app/services/model_providers/presets.py`（预设清单 + 上游类型的事实源）、
> `backend/app/services/model_providers/anthropic_provider.py`（Anthropic 适配器）、
> `backend/app/services/model_providers/local_catalog.py`（能力存储）、
> `backend/app/services/model_providers/model_connection.py`（鉴权方式）、
> `backend/app/core/model_capabilities.py`（能力模型）、
> `backend/app/api/v1/integrations/model.py`（只读端点）。
>
> **测试**：`backend/tests/models/test_model_presets.py`、`backend/tests/models/test_anthropic_provider.py`
> （全部用 `httpx.MockTransport` 打桩，不联网、不装 Anthropic SDK）。

## 1. 问题

1. **预设清单只有前端有**。`frontend/src/features/organization/ModelProviders.tsx` 里
   硬编码了 4 个供应商（DeepSeek / MiniMax / Kimi / Qwen），后端没有对应清单。
   字段只有 name / base_url / models，**不带能力与推理元数据**；两处各写一份，
   加一个供应商要改两个地方。
2. **鉴权方式写死 Bearer**。`ModelConnection.headers` 永远返回
   `Authorization: Bearer {api_key}`，而 Anthropic 要的是 `x-api-key` +
   `anthropic-version`——直接复用必 401。
3. **能力只活在环境变量里**。`MODEL_CAPABILITIES` 是唯一来源，没有任何存储，
   也没有任何 route 能写它；目录库里存着「这台机器接了什么模型」，却存不下
   「这个模型能不能看图」。
4. **未知 kind 静默落 Mock**。`backend/app/services/model_providers/gateway.py:105`
   的 `build_provider()` 认不出的 kind 直接返回 MockProvider。症状是
   「某个模型一句话都不说」，与「上游类型写错了」之间没有任何线索。

## 2. 根因

**数据模型缺字段**：上游只有「地址 + 密钥」两个概念，没有 kind / protocol /
auth_method，于是每接一种协议就要改 provider 层的假设（这次是鉴权头）。

**能力没有落点**：能力被当成部署期的一次性环境变量，而不是「这台机器上某个模型
的当前配置」——所以它既不能按上游区分，也没法在界面上改。

**失败被降级掉了**：认不出的配置被当成「用 Mock 兜着」，配置错误因此从
「启动时报错」变成「运行时沉默」。

## 3. 方案

### 3.1 预设清单：单一事实源

`backend/app/services/model_providers/presets.py` 持有预设清单
（`ProviderPreset`：id / name / base_url / kind / protocol / auth_style / models /
默认能力 / 推理档位），`load_provider_presets()` 返回它。

- 前端原来那 4 个预设**逐字保留**地址与模型 id（改了会让已有用户的「一键填表」
  指向别的地方）；另加 Anthropic 与本地 Ollama。
- 同一个文件里定义 `PROVIDER_KINDS`：**上游类型的唯一事实源**，
  注册表校验与网关建 provider 都以它为准。
- 清单在**导入时**就校验（id 唯一、字段完整、kind/protocol/auth_style 合法）：
  清单是代码常量，里面有错就是 bug，不该等到某个页面调它才暴露。

### 3.2 只读端点

`GET /api/v1/models/presets`（`backend/app/api/v1/integrations/model.py:89`），
权限 `read`（预设里只有公开地址与模型 id，没有任何凭据）。

### 3.3 鉴权方式

`backend/app/services/model_providers/model_connection.py:41`：
`ModelConnection` 增加 `auth_style`（`bearer` / `x-api-key` / `none`），
`headers` 按方式生成：

| auth_style | 请求头 |
|---|---|
| `bearer` | `Authorization: Bearer {key}`（**与改动前逐字节一致**） |
| `x-api-key` | `x-api-key: {key}` + `anthropic-version: 2023-06-01` |
| `none` | 不带鉴权头（本地 Ollama） |

**未知方式直接报错**：静默落回 Bearer 会把「配错了」变成「401」。

### 3.4 Anthropic 适配器

`backend/app/services/model_providers/anthropic_provider.py:141`（`AnthropicProvider`）。
**不引入 `anthropic` SDK**——本仓 provider 层全是 httpx + `httpx.MockTransport`
打桩，SDK 不可 mock，测试就会依赖真装 Anthropic。

与 OpenAI 形状的差异逐条处理：

| | 处理 |
|---|---|
| system | **顶层字段** `system`（不进 messages） |
| content | **block 数组** `[{"type":"text",...}]` |
| 工具定义 | OpenAI 的 `function` → Anthropic 的 `input_schema` |
| 工具调用 | 历史里的 `tool_calls` → content 里的 `tool_use` block |
| 工具结果 | `role:"tool"` 消息 → **user** 消息里的 `tool_result` block（带 `tool_use_id`） |
| 结束原因 | `stop_reason`（不找 `finish_reason`） |
| token | `input_tokens` / `output_tokens` → `prompt_tokens` / `completion_tokens`（**自己映射**：`_usage_fields()` 不认这两个名字，映射错了会被网关当成「模型没上报」而按预留额记账） |

图片：`data:` URI → base64 source，`http(s)` 地址 → url source（平台不下载图片）。

错误映射与既有 provider 一致：上游 4xx/5xx → 502 且 `provider_status` 原样透出
（网关靠它区分「可重试」与「重试也没用」），超时 → 504，传输错误 → 502。

### 3.5 目录库能力存储

`backend/app/services/model_providers/local_catalog.py`：

- `providers` 表加 `capabilities` JSON 列。该表是 `CREATE TABLE IF NOT EXISTS` 建的，
  **代码更新不会重建表**，所以加列必须自己 ALTER：
  `backend/app/services/model_providers/local_catalog.py:154` 先查 `PRAGMA table_info`，
  缺列才 `ALTER TABLE ... ADD COLUMN`。读路径对缺列与坏 JSON 都容错（能力读不出来
  不该让整个供应商列表挂掉）。
- 能力块 `CapabilityBlock`：`default`（供应商级默认）+ `models`（按模型覆盖）。
  能力本身用 `ModelCapabilities`（`extra="forbid"`）：写错一个字段名在**保存时**
  就是 422，不会存成半截数据。
- `catalog_capabilities()`（`backend/app/services/model_providers/local_catalog.py:219`）
  按「模型 → 供应商默认」两级查。

### 3.6 优先级：目录库 > 环境变量

`backend/app/services/model_providers/registry.py:209`：`capabilities_for()` 先查目录库
（**只对目录库里的供应商**），没配才回落环境变量。
**环境变量那条路径的行为逐字节不变**——只有目录库里的供应商会多一次目录查询。

### 3.7 能力模型扩展与两种解析行为

`backend/app/core/model_capabilities.py:24`：adapter Literal 增加
`anthropic_budget` / `dashscope` / `status_only` / `thinking_nested_effort`，
每个都有对应的 `reasoning_fields()` 映射，且**默认 opt-in**
（`adapter` 默认 `None`，不配置就一个字段都不发，对现有回归零影响）。

能力模型是 `extra="forbid"`：遇到未知字段**整条记录读不出来**。
`backend/app/core/model_capabilities.py:128` 的 `parse_capabilities()` 提供两种行为，
两种都有测试钉住：

- `strict=True`（保存前校验用）：未知字段 / 非法类型直接报错；
- `strict=False`（运行期读用）：未知字段丢掉、已知字段照读；版本比当前新就读不懂
  （返回 None，让调用方回落，而不是瞎解释）。

`version` / `schema_version` 是元字段，两种模式下都先剥掉。

### 3.9 前端：预设读接口 + 能力编辑区

`frontend/src/features/organization/ModelProviders.tsx`：

- **预设改读后端**：`api.modelPresets()`（`GET /api/v1/models/presets`）成为唯一事实源，
  清单里多了 Anthropic 与本地 Ollama 两个。**读失败时回落原来的 4 条硬编码**——
  后端不可达时预设区不能变空。
- **能力编辑区**（新建 `ModelCapabilitiesEditor.tsx`）：供应商级默认能力
  （`CapabilityBlock.default`）+ 按模型覆盖（`CapabilityBlock.models`）；
  vision / embedding / rerank 三个开关，`max_input_tokens` 输入（上下文候选过滤），
  adapter 下拉（7 个合法值），mode 下拉（auto / enabled / disabled），
  effort 输入（用预设的 `reasoning.efforts` 提示档位）。
- **「没改就不发」**：能力草稿带 `dirty` 标记，用户没碰过能力控件时
  **payload 里不出现 `capabilities` 键**（后端 `None` = 不改能力）。
  否则「打开对话框又保存」会把用户没碰过的能力清掉。
- 点预设卡片时把该预设的 `capabilities` 与 `reasoning.adapter` 带进草稿作为初值。
- 序列化逻辑抽成纯函数（`buildCapabilityPayload` / `buildProviderSavePayload` /
  `capabilityDraftFromProvider` / `presetCapabilityDraft`），
  `frontend/src/features/organization/ModelCapabilities.test.ts` 有断言钉住
  「没改就不发」与「字段名与后端一一对应」。

### 3.10 未知 kind 必须失败

- `backend/app/services/model_providers/registry.py:346` 的 `validate_provider_kinds()`
  在构建注册表时校验上游类型：未知 kind **启动失败**（与 `validate_routes` 同一立场）。
- `backend/app/services/model_providers/gateway.py:105` 的 `build_provider()` 认不出的
  kind 抛错，不再静默返回 MockProvider。

## 4. 边界

1. **Anthropic 只走 `MODEL_PROVIDERS`**。legacy 单上游（`MODEL_PROVIDER`）没有
   Anthropic 的地址/密钥配置项，那条路径仍然合成 `openai_compatible` / `ollama` / `mock`。
2. **预设不含凭据、也不改变任何运行期行为**。预设只是「填表时的建议值」，
   真正生效的是目录库里存的那份配置。
3. **能力按供应商 + 模型两级**，不跨供应商共享；只有目录库里的供应商会读目录能力。
4. **老库（没有 `capabilities` 列）照样能读**：读路径容错，写入时补列。
5. **扩展思考默认关闭**：`anthropic_budget` 的 `budget_tokens` 必须小于 `max_tokens`，
   默认打开反而会让「没配能力的用户」直接被上游拒。
6. **图片不下载**：只把地址交给上游（`data:` URI 由上游直接解 base64）。
7. **供应商的 `kind` 列不在本次范围**：目录库里的供应商仍然是
   `openai_compatible` 协议；给目录库加 `kind` 列是另一件事（见 §5.2）。

## 5. 明确不做

### 5.1 不做能力的自动探测

真探测要发一次 embedding 请求（对只读检查副作用太大），名字启发式又会把
「像 embed 的模型」当成事实。这次只提供**人工配置 + 存储**，不猜。

### 5.2 不做更多厂商适配器与目录库的 `kind` 列

本次只加 Anthropic 一个适配器（协议差异最大的那个），其余厂商仍走 OpenAI 兼容层。
目录库 `providers` 表的 `kind` 列、注册表按目录 kind 路由，也留给后续——避免与
正在并行的 Ollama 管理改动互相踩。
