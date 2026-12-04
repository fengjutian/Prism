# Prompt 防火墙 / 内容审核

> 状态：**已实现**（V1.2）。代码：`backend/app/services/governance/guardrails.py`、
> `backend/app/api/v1/governance/governance.py`、`frontend/src/features/guardrails/GuardrailsPanel.tsx`。
> 迁移：`c1f4a9b7d2e5_add_semantic_cache_and_guardrails.py`。

## 1. 问题

模型会把用户输入原样带进上下文，也会把敏感内容原样带回界面：手机号、身份证、
银行卡、平台 API Key、私钥块都可能出现在对话、日志与后续训练数据里。

把规则塞进配额/路由层会让两层都不可测；也不能只在前端做——前端过滤挡不住 API
与渠道入口。需要一层独立的、在服务端必经路径上的检查点。

## 2. 方案

### 2.1 两条方向、三种动作

```text
input  ── 调模型前检查用户消息
output ── 回复落库前检查模型回答
```

| 动作 | 行为 |
|---|---|
| `block` | 运行失败，返回稳定错误码 `guardrail_blocked`；不调用模型（input）/ 不落库（output） |
| `redact` | 命中片段替换为 `[REDACTED]`，其余内容照常 |
| `log` | 放行，但写命中事件 |

策略是**租户级**的：`guardrail_policies`（name / direction / action / rules / enabled）。
规则是 `[{"name", "pattern", "flags?}]`；保存时由后端 `re.compile` 校验，非法正则 422。

内置两组预设（创建策略时由前端填入，不是运行时依赖）：

- PII：手机号、身份证、银行卡、邮箱；
- 密钥：`oak_`、AWS Access Key、`sk-`、私钥块。

### 2.2 运行时位置

```text
用户消息
  └─ input guardrail（block / redact / log）
       └─ 语义缓存查找
            └─ 模型流
                 └─ output guardrail（存在 output 策略时先缓冲整段再检查）
                      └─ 落库 / SSE
```

- **输入**在 `AgentRuntime._start` 的最前面检查，早于建 Run 与写用户消息；
  被拦截时事件先 `commit` 再抛错，避免异常回滚把「为什么被拦」一起丢掉。
- **输出**在 `_ModelPort` 的 `StreamDone` 处检查。存在 output 策略时**先缓冲**
  本轮模型文本：拦截就一帧 `delta` 都不发，直接 `guardrail_blocked`；脱敏则只发
  脱敏后的整段文本。没有 output 策略时完全走原来的逐 token 流，不引入延迟。
- 工具中间结果、知识库文档、历史消息目前**不检查**，见边界。

### 2.3 事件与审计

`guardrail_events` 只存：策略 id、方向、动作、规则名、内容 SHA-256、内容长度、run_id。
**不存原文**，事件表不是第二份内容库。命中同时写 `guardrail.hit` 审计
（`GUARDRAIL_AUDIT_ENABLED`，审计 detail 也只有规则名与动作）。

### 2.4 接口与界面

| 用途 | 接口 |
|---|---|
| 预设 | `GET /api/v1/guardrails/presets` |
| 策略列表/新建/改/删 | `GET/POST /api/v1/guardrails/policies`、`PATCH/DELETE .../{id}` |
| 命中事件 | `GET /api/v1/guardrails/events?limit=&direction=` |

写策略需要 `write:policy`（admin）；读需要 `read`。侧栏「组织与权限 → 内容审核」
提供策略表格（启用开关、编辑、删除）与命中事件表。

### 2.5 开关

```bash
GUARDRAIL_ENABLED=false      # 总开关，默认关
GUARDRAIL_FAIL_OPEN=true     # 规则引擎异常时放行并记事件
GUARDRAIL_AUDIT_ENABLED=true
```

总开关关闭时所有检查是零成本 no-op；开启后仍按租户策略执行。

## 3. 边界（明确不做）

- **不接外部分类器**：需要额外服务、超时降级与模型版本治理，先留边界，不当成已实现。
- **不做图片 OCR 审核**：图片走视觉模型，文本规则覆盖不到。
- **不检查工具结果与知识库文档**：它们可能含敏感数据，但这属于 DLP 全量方案，
  不是这一层的范围；需要时在工具网关另加检查点。
- **不替代工具策略与网络白名单**：guardrail 管「文本内容」，不管「能不能执行」。
- **不做跨租户共享规则**：策略按租户隔离；平台级统一策略需要另做。

## 4. 验证

- `backend/tests/governance/test_guardrails.py`：非法正则 422、输入 block 不产生消息、
  输入 redact 落库为脱敏文本、输出 block 返回 `guardrail_blocked` 且事件可查、
  流式拦截一帧 delta 都不发、事件哈希与长度正确、停用策略后放行。
- 输出拦截前先 `commit` 事件，失败运行的 `finalize_failure` 回滚不会吞掉命中记录。
- 前端 `GuardrailsPanel.test.tsx` 覆盖页签与只读权限提示。
