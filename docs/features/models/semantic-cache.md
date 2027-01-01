# 语义缓存

<!-- acceptance: semantic-cache status: implemented -->
验收状态：**语义缓存已落地**（[验收证据](../../acceptance/evidence/semantic-cache.md)）

> 状态：**已实现**（V1.2）。代码：`backend/app/services/agents/models/semantic_cache.py`、
> `backend/app/api/v1/governance/governance.py`、`frontend/src/features/studio/AgentStudio.tsx`。
> 迁移：`c1f4a9b7d2e5_add_semantic_cache_and_guardrails.py`。

## 1. 问题

同一类「无工具、无检索」的确定性问答会被反复计费：客服 FAQ、产品说明、固定格式的
结构化输出。模型每次都要重新推理，成本和延迟都花在重复劳动上。

直接对所有请求做缓存会踩三个坑：

1. **有副作用的运行不能复用**：工具调用、知识库/记忆注入、附件/图片，结果取决于
   当时的外部状态；
2. **配置改了旧答案就是错的**：换模型、改系统提示词、换技能之后，缓存必须失效；
3. **租户之间不能串**：相似问题命中别家租户的答案属于数据泄露。

## 2. 方案

### 2.1 只缓存「确定性问答」

开启需要两层开关：

```text
SEMANTIC_CACHE_ENABLED=true（全局）
+ Agent.semantic_cache_enabled=true（按 Agent）
```

运行时还要同时满足：

- 没有可用工具（`tool_names == []`，含 `artifact.read` 的旁路也算有工具）；
- 没有注入长期记忆或团队清单（`memory_chars == 0 and team_chars == 0`）；
- 没有图片、没有附件（附件在进入运行时前已拼进 content，按标记识别）；
- 最终回答非空，且这一轮 `tool_calls == 0`；
- 不是从审批检查点续跑的运行。

### 2.2 缓存键 = Agent + 配置指纹 + 归一化 prompt

```text
config_hash = sha256(model + "\0" + 实际 system prompt)
prompt_hash = sha256(normalize(prompt))
normalize   = 去空白/标点、英文小写
```

system prompt 里已经包含技能、模式提示、团队/记忆注入（后两者本来就不允许命中），
所以**改提示词/技能/模型后旧条目自然不命中**，不需要后台失效任务。

查询时先按 `prompt_hash` 精确命中；否则用平台现有的 `local-hash-v1` 向量算余弦，
阈值 `SEMANTIC_CACHE_THRESHOLD`（默认 0.97）。TXT「你好」与「你好！」归一化后
是同一条；更远的改写交给阈值。

### 2.3 命中与写回

- 命中：把 `hit_count + 1`、`last_hit_at` 更新，然后直接用缓存回答走正常的
  `_finish`（落 user/assistant 消息、Run 成功、计费快照 0 token）。运行事件里记
  `cache.hit`（score / entry_id），流式会先发 `run.started`，再发整段 `delta`。
- 写回：成功收尾后记 `cache.store`；写缓存失败只记日志，不影响已经成功的运行。
- 清理：`expires_at` 到期后查询即不命中；后台 `sweep_loop` 定期删除过期行。
  单 Agent 超过 `SEMANTIC_CACHE_MAX_ENTRIES` 时淘汰最旧条目。

### 2.4 接口与界面

| 用途 | 接口 |
|---|---|
| 统计 | `GET /api/v1/agents/{id}/semantic-cache` → `{entries, hits}` |
| 清空 | `DELETE /api/v1/agents/{id}/semantic-cache`（`write:agents`） |

Agent Studio 的「模型与提示词」分区有开关、条数/命中数与「清空缓存」按钮；
开关属于配置草稿，保存后随 `PATCH /agents/{id}` 生效。

## 3. 边界（明确不做）

- **不跨 Agent / 跨租户**：键里带 `agent_id`，数据层再按 `tenant_id` 过滤。
- **不做流式中间态缓存**：只缓存最终回答；流式命中时一次性发整段文本。
- **不缓存工具结果**，也不缓存带知识库/记忆/附件/图片的运行。
- **不做主动失效任务**：配置指纹与 TTL 已经覆盖；手动清空是兜底。
- **不是真语义模型**：`local-hash-v1` 是词面向量，同义改写命中率有限。换 embedding
  时维度必须一致，旧条目会因维度不符被跳过（不会误命中）。

## 4. 验证

- `backend/tests/agents/test_semantic_cache.py`：默认关闭、同义（标点）命中、配置变更失效、
  清空、阈值拒绝、`config_hash` 不匹配不命中。
- 运行时由 `HarnessRun` 在读缓存前判定 eligibility；命中时不会创建模型调用。
- 迁移与模型一致性由 `tests/platform/test_migrations.py` 覆盖。
