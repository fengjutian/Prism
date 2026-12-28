# 降级登记表（Graceful Degradation Registry）

> 对标：Spring Boot Actuator 的 health indicator 分级、Kubernetes 的 `Ready` / `Available`
> conditions——借的是「状态分四态、不糊成布尔」，不引入任何依赖。
> 状态：**已实现**（v1：16 项部署级能力探测 + 只读接口 + 运行时设置页展示；
> 请求级降级仍走日志与运行事件）

配套：[版本与更新检查](version-and-update-check.md)、[AI 网关](../models/ai-gateway.md)、
[持久化记忆库](../knowledge/memory-library.md)、[执行器沙箱后端](../execution/executor-sandbox-backends.md)、
[API 契约](../../api-contract.md)。

## 1. 问题：降级一直在发生，但没人能整体回答

三个实例，三种残缺：

- A 没装 `python-multipart`——上传按钮一按就 501；
- B 没配 `SECRETS_KEY`——建渠道 503；
- C 的 OCR 只装了一半——扫描件索引任务报错。

它们都「能启动、能聊天」，所以监控全绿。要回答「这台部署还缺什么」，只能翻启动日志、
逐个点按钮，或者读代码。**日志是时序的，回答不了「现在」**——运维补装一个依赖之后，
没有任何地方会告诉你「还差哪几个」。

## 2. 两种降级，不要混

| | 部署级 | 请求级 |
|---|---|---|
| 何时确定 | 启动时就定了（依赖 / 配置） | 跑到那一步才知道 |
| 例子 | multipart、Pillow、OCR、PDF / Office 解析、嵌入后端、python-docx、`SECRETS_KEY`、`ldap3`、`octop-browser`、`git`、OTLP exporter | 技能被删、单库检索失败、熔断打开、视觉模型不可用 |
| 能否快照 | 能，且成本可以忽略 | 不能——没有稳定的查询时机 |
| 归属 | 本登记表 + `GET /operations/degradations` | 日志、运行事件、审计 |

把两者塞进同一张表，会让「装个依赖就好了」和「重试一次就好了」看起来一样。

## 3. 四种状态

`available` / `degraded` / `disabled` / `unknown`，**不用布尔**：

- `degraded`：装了但坏了，或缺配置——**需要动作**；
- `disabled`：刻意关掉（`BROWSER_ENABLED=false` 默认关）——不是故障。
  混进 `degraded` 会让看板永远红着，然后没人再看它；
- `unknown`：探测本身失败。看板自己挂掉，是最没有说服力的故障。

## 4. 全量降级清单

可见性分三级：**A** 静默留痕（只写日志/事件）、**B** 用户可见、**C** 显式拒绝
（不是降级——宁可失败也不给出错误结果，单列在 §4.8）。

### 4.1 模型与网关

| 触发 | 降级行为 | 级别 | 位置 |
|---|---|---|---|
| 上游连接失败 / 超时 / 429 / 5xx，且**尚未吐首个 token** | 同候选退避重试，再沿 `fallbacks` 候选链换上游 | A | `backend/app/services/model_providers/gateway.py` |
| 已经吐出首个 token 后失败 | **不重试**（会造成重复或拼接错乱），直接失败 | C | 同上 |
| 熔断打开（30s 窗口、≥20 样本、错误率 >50%） | 跳过该 `(上游, 模型)`，走 fallback；15s 后半开，只放 1 个探测 | A | `backend/app/services/model_providers/circuit.py` |
| 所有候选都熔断 / 全失败 | `503 model_unavailable` | B | `backend/app/core/errors.py` |
| 上游没报 usage | 按预留额结算（`usage_source=reserved`），不当作 0 | A | `backend/app/services/usage_reporting/quota.py` |
| 运行 token 预算耗尽 | 停止工具循环，用当前回答收尾，发 `run.budget_exhausted`，状态仍 `succeeded` | B | `backend/app/services/agents/runtime/agent_runtime.py` |
| Ollama 流里混入非 JSON 行（服务端日志等） | 跳过该行，不整条失败 | A | `backend/app/services/model_providers/ollama_provider.py` |
| 语义缓存里向量维度对不上（换过 embedding 实现） | 跳过旧条目，不返回跨空间的相似度 | A | `backend/app/services/agents/models/semantic_cache.py` |

### 4.2 知识与记忆

| 触发 | 降级行为 | 级别 | 位置 |
|---|---|---|---|
| 记忆检索任何异常 | 当作「没有记忆」，不影响对话 | A | `backend/app/services/memory_store/library.py` |
| 记忆捕获抛异常 | 只记 warning，回复照常返回 | A | 同上 |
| 记忆提炼失败（模型不可用 / 非 JSON） | 返回 `failure_reason`，不抛到请求 | A | 同上 |
| 提炼队列满（200） | 丢弃该会话并记日志，绝不阻塞回复 | A | `backend/app/services/memory_store/extract_worker.py` |
| 会话挂的某个知识库检索失败 / 换了嵌入空间 | 只跳过这个库，其余照常注入 | A | `backend/app/services/conversations/conversation_knowledge.py` |
| 检索片段被内容审核拦截 | 注入**占位符**而不是静默丢掉——模型要知道「存在但不可用」 | B | 同上 |
| 重排模型不可用 | 用初始排名，`rerank_status=fallback`；知识库诊断里注明，聊天路径额外汇 `knowledge.rerank.fallback` 运行事件 | B | `backend/app/services/knowledge_base/knowledge.py` |
| OCR 引擎不可用 | 索引任务写 `index_error` 并说明装什么，不产出空文档 | B | `backend/app/services/knowledge_base/ocr.py` |
| 单页扫描件抽不出文本 | 明确报错；混合型 PDF 按页拼回，不整篇静默丢 | B | `backend/app/services/knowledge_base/parsing.py` |
| SQLite 未编 FTS5 | 产物全文索引禁用，子串召回照常 | A | `backend/app/services/artifacts/index.py` |
| 产物没有文本层 / 没有解析器 | 返回空串并跳过这个产物，不报错 | A | `backend/app/services/artifacts/index.py` |

### 4.3 对话与上下文

| 触发 | 降级行为 | 级别 | 位置 |
|---|---|---|---|
| 技能被删 / 改名 / 停用 | 运行时**跳过**该技能，Agent 照常跑（写入侧 422 拦截；回滚时缺失 422、停用则成功但响应报 `inactive_skills`） | A | `backend/app/services/skills_catalog/skills.py` |
| 技能内容超过 `SKILL_MAX_CHARS` | 截断并追加「已截断」标记 | B | 同上 |
| 人设代号在档案里下线 | `render_runtime_persona()` 返回空串 + warning，不抛 404 | A | `backend/app/services/persona/loader.py` |
| 视觉模型不可用 | 这一轮不带图回灌，运行继续；发 `workspace.image.skipped` 事件（原因 + 张数，不带路径） | B | `backend/app/services/agents/runtime/agent_runtime.py` |
| 上下文超预算 | 按预算裁剪历史，工具调用与结果成对处理 | B | `backend/app/services/conversations/context.py` |
| 消息里的 `javascript:` / `data:` 协议 | 降级成纯文本，不给可点击入口 | B | `frontend/src/features/chat/messages/markdown.tsx` |
| token 字段整组缺失 | 显示「—」，不显示 0、不估算 | B | `frontend/src/features/runs/RunsPanel.tsx` |

### 4.4 工具与技能

| 触发 | 降级行为 | 级别 | 位置 |
|---|---|---|---|
| 清单里写了未知 `ui.renderer` | 插件仍可用，渲染器降级为默认并记日志 | A | `backend/app/services/integrations/plugins.py` |
| 插件前端组件抛错 | error boundary 退回内置 JSON 渲染 | B | `frontend/src/features/chat/messages/PluginUiBoundary.tsx` |
| 钩子崩溃 / 输出非 JSON / `ok:false` | 放行（原参数、原结果），只记 warning | A | `backend/app/services/integrations/plugin_hooks.py` |
| 钩子插件已卸载但绑定还在 | 跳过该绑定，不连带删租户数据 | A | 同上 |
| 未装 `python-multipart` | 五个上传端点降级为 501，其余接口正常 | B | `backend/app/api/uploads.py` |
| `BROWSER_ENABLED=true` 但未装 `octop-browser` | `browser.*` 不注册，记 warning | B | `backend/app/services/browser/tools.py` |
| 插件 / 技能包 / Agent 模板 / MCP 清单里单个条目损坏 | 跳过该条目，不影响其它条目 | A | `backend/app/services/integrations/mcp_servers.py` |
| 内置技能 / 出厂工具目录同名已存在 | 跳过，不覆盖用户改过的正文 | A | `backend/app/services/skills_catalog/builtin_skills.py` |

### 4.5 执行与产物

| 触发 | 降级行为 | 级别 | 位置 |
|---|---|---|---|
| Pillow 缺失 | 头像只按字节上限校验（跳过像素边长）；工作区图片不缩放 | A | `backend/app/services/agents/catalog/avatars.py`、`backend/app/services/artifacts/workspace_image.py` |
| 未装 `pypdf` | PDF 导入回 **501**（不是 500），其它格式不受影响 | B | `backend/app/services/knowledge_base/parsing.py` |
| 未装 `python-docx` / `openpyxl` | 对应的 docx / xlsx 导入回 **501** | B | 同上 |
| 未装 `python-docx` | `.docx` 预览 / 编辑回 **422**，产物本身仍可下载 | B | `backend/app/services/artifacts/doc_edit.py` |
| 系统没装 `git` | 工作区仓库操作回 **501**，其余功能正常 | B | `backend/app/services/git/repo.py` |
| 图片尺寸解析失败 | 宽高留空，不影响回灌 | A | `backend/app/services/artifacts/workspace_image.py` |
| docx → Markdown 遇到围栏代码块 | 降级成行内等宽代码 | B | `docs/features/execution/doc-preview.md` |
| 执行器不可用 | `backend_unavailable` 显式失败（**不是**降级） | C | `backend/app/workflows/backends.py` |

### 4.6 集成与渠道

| 触发 | 降级行为 | 级别 | 位置 |
|---|---|---|---|
| IM 入站图片 / 文件（v1 未接下载解析） | 返回 `unsupported_parts=("image",)`，宿主回「暂不支持图片」——**能解释的降级** | B | `docs/features/integrations/im-gateway-package.md` |
| 渠道队列满 / 单条超时 | 满 → `BusyError` → 503；超时 → `ERROR` 事件 | B | 同上 |
| 未配置 `SECRETS_KEY` | 渠道 / Secret 写入 503，**不降级成明文** | C | `backend/app/services/channels/config.py` |
| 存储 URL 留空 | 明确报错，不静默退回本地后端 | C | `backend/app/services/storage/registry.py` |

### 4.7 运维与前端

| 触发 | 降级行为 | 级别 | 位置 |
|---|---|---|---|
| 更新检查失败（断网 / 超时 / 源形状怪） | 「无法检查」，`update_available=null`，不报错 | B | `backend/app/core/version.py` |
| 偏好写回失败 | 静默降级，本地偏好继续生效 | A | `frontend/src/preferences/Preferences.tsx` |
| 工具 / MCP / 钩子端点不可用 | 面板降级为空列表，并给出「加载失败 + 重试」；空态文案改为「无法判断」 | B | `frontend/src/features/tools/ToolsPanel.tsx` |
| 备份导入遇到同名技能 / 工具 | 跳过并计入 `skipped`，不覆盖现有数据 | A | `backend/app/services/backup/service.py` |
| 专家市场卸载时资源被改过 | 留在原地并列出来，不删 | B | `backend/app/services/agents/catalog/expert_market.py` |
| 根路径链接 / 前端资源端口没起 | 启动页给出「服务器设置」入口，不只报错 | B | `frontend/src/App.tsx` |

### 4.8 显式失败：这些地方**故意不降级**

写在这里是为了防止「顺手加个 fallback」把安全边界拆掉：

- `SECRETS_KEY` 未配置 → 503，绝不落明文；
- 敏感级别非法 → 422，不猜成 `L1`（静默降级比报错更危险）；
- 嵌入维度不等 → 报错，不返回 `0.0`（会被上层当成「没有命中」）；
- 扫描件抽不出文本 → 报错，不产出空文档；
- 未知模型 `kind` / provider 配置 → **启动失败**，不落 Mock；
- 存储 URL 留空 → 报错，不退回本地；
- 沙箱后端 gVisor 不可用 → 报错，**不退回 Docker**（静默降级会让隔离强度低于运维预期）；
- 终端隔离执行器未启用 → 501，**不自动**落宿主 `subprocess`；宿主直跑必须由运维显式打开
  `TERMINAL_LOCAL_ENABLED`（默认关闭，见 [terminal.md](../tools/terminal.md) §8），
  打开后仍保留白名单并额外拒绝 `find` / 绝对路径 / `..`；
- 插件市场版本更旧 → 409，只有显式 `allow_downgrade=true` 才换；
- ONNX / 远程嵌入配坏了 → 424 / 503，**不退回 `local-hash`**（换向量空间会让老索引静默失效，比报错更危险）；
- 引用了不存在的工具 / 审批链 / 知识库 id → 422。

## 5. 现状缺口

本次审计发现的四条请求级缺口已全部补齐：

| 缺口 | 处理 | 落点 |
|---|---|---|
| 视觉回灌被静默跳过 | 发 `workspace.image.skipped`（原因 + 张数，不带路径） | `backend/app/services/agents/runtime/agent_runtime.py` |
| 前端把端点故障显示成空列表 | 空态与失败分开，失败给「加载失败 + 重试」 | `frontend/src/features/tools/ToolsPanel.tsx` |
| 技能回滚后不生效却报成功 | 回滚响应带 `inactive_skills`，前端 `message.warning` | `backend/app/api/v1/agents/agent_version.py` |
| 重排降级只在知识库诊断里 | 聊天路径额外汇 `knowledge.rerank.fallback` 运行事件 | `backend/app/services/conversations/conversation_knowledge.py` |

**剩下的都不是「加信号」能解决的**：比如「上游没报 usage 只能按预留额结算」是
上游协议缺陷，只能靠 `usage_source` 让报表如实标注；这类应该进指标的
`data_quality` 维度，而不是塞进运行事件。所以本表到此为止——继续往里加
只会把「发生了什么」和「测得准不准」混成一件事。

## 6. 方案：登记表 + 只读快照

### 6.1 数据结构

```python
@dataclass(frozen=True)
class Capability:
    id: str          # 稳定标识：前端、告警、runbook 都靠它对齐
    area: str        # 域
    label: str       # 给人看的名字
    location: str    # 降级实现的落点
    fix: str         # 怎么恢复（命令 / 配置项）
    probe: Callable[[], ProbeResult]
```

`probe()` 返回 `(status, reason)`。**加一项能力 = 加一个 `Capability`**，
不新增端点、不新增前端页面。

### 6.2 探测的三条约束

1. **不联网、不写库**：只查「本地依赖在不在」「配置填没填」。健康检查自己超时，
   比没有健康检查更糟；
2. **单点失败不拖垮整张表**：某个探测抛异常记 `unknown`，接口照常 200；
3. **不自动修复**：只报「缺什么、怎么补」，装不装是运维的事。

### 6.3 当前登记项

| id | 能力 | 探测 |
|---|---|---|
| `upload.multipart` | 五个上传端点 | `multipart_available()` |
| `knowledge.ocr` | 扫描件 OCR | `get_ocr_provider()` 是否 `DisabledOcrProvider`；pytesseract 缺 `pypdfium2` 只算半残 |
| `knowledge.pdf_parse` | PDF 文本抽取 | `pypdf` 是否可导入 |
| `knowledge.office_parse` | docx / xlsx 文本抽取 | `python-docx` / `openpyxl` 是否可导入 |
| `knowledge.embedding` | 嵌入后端（local-hash / onnx / remote） | 按后端：`local-hash` 恒可用；`onnx` 查运行时 + tokenizer + 模型文件；`remote` 查 HTTPS 地址 / 模型 / 密钥 |
| `artifact.doc_preview` | docx 预览 / 编辑 | `docx_available()` |
| `agent.avatar.pixel_check` | 头像像素校验 | `PIL` 是否可导入 |
| `artifact.workspace_image.resize` | 工作区图片缩放 | 同上 |
| `artifact.fulltext_index` | 产物内容全文索引（FTS5） | 配置开关 + 内存库试建 FTS5 虚表 |
| `tools.browser` | `browser.*` 工具 | `BROWSER_ENABLED` + `octop_browser` |
| `tools.git` | 工作区仓库操作（`git.*`） | `git_available()`（`shutil.which("git")`） |
| `governance.secrets` | Secret / 渠道凭据加密 | `secrets.configured()` |
| `identity.ldap` | LDAP 登录 | `LDAP_ENABLED` + 必填配置 + `ldap3` |
| `identity.oauth` | OAuth 授权码登录 | `OAUTH_LOGIN_ENABLED` + 五个必填配置 |
| `identity.oidc` | OIDC / JWT 登录 | issuer / audience / JWKS 三项配齐；只配一部分 = `degraded` |
| `observability.otlp` | OTLP trace / 指标导出 | `OTEL_ENABLED` + endpoint + exporter 包 |

## 7. 接口

`GET /api/v1/operations/degradations`，`read` 权限：

```json
{
  "generated_at": "2026-12-05T05:00:00Z",
  "summary": {"total": 16, "available": 10, "degraded": 3, "disabled": 3, "unknown": 0},
  "capabilities": [
    {
      "id": "upload.multipart",
      "area": "上传",
      "label": "文件上传（知识库 / 技能包 / 插件包 / MCP 包 / 头像）",
      "status": "degraded",
      "reason": "未安装 python-multipart：五个上传端点返回 501，其余接口正常",
      "fix": "pip install python-multipart 后重启",
      "location": "backend/app/api/uploads.py"
    }
  ]
}
```

**不放进 `/health`**：健康检查的语义是「进程能不能服务请求」，没装 Pillow 的实例
照样健康。混进去会让编排系统去重启一个没病的容器。

前端在**运行时设置页**底部（`CapabilityDegradations`）：

- 顶部四个计数（正常 / 降级 / 已关闭 / 未知），「已关闭」单独计数，不与「降级」合并；
- 表格列出能力、状态、原因、恢复命令、代码位置；
- **读不到时显示「降级状态加载失败 + 重试」，不显示空表**——空表会被读成
  「一切正常」，那是这类看板最坏的误导；
- 与运行时配置**分开请求**：配置开关关着时仍然显示降级快照。

## 8. 边界（不做什么）

- **不做自动修复**：不在启动时 `pip install`，也不自动改配置；
- **不替代监控**：这是一个拉取式快照，不推告警、不落时序库。要趋势就接现有的
  OpenTelemetry 管线，不在这里造第二个指标系统；
- **不登记请求级降级**（见 §2），也不做「历史降级次数」统计——那是日志/指标的事；
- **不跨进程汇总**：每个 worker 各报各的。多副本下部署形态一致，差异只会来自
  热更新，这一版不为此引入中心存储；
- **不登记「会拖垮本接口」的故障**：比如 `RATE_LIMIT_BACKEND` 配错会让**每个**
  认证请求 500，包括这个看板自己——它属于启动自检 / 健康检查，不是降级快照；
- **不新开导航项**：前端嵌在运行时设置页底部，不为一个只读列表加一级菜单。

## 9. 测试

`backend/tests/operations/test_degradations.py`：

- 接口返回的 id 集合 == `CAPABILITIES`，`summary.total` 对得上；
- id 唯一；每项都有 `fix` 与 `location`（只报「坏了」不报「怎么修」等于没报）；
- 缺 `python-multipart` → `degraded`，理由里带 501，接口仍 200；
- 缺 `SECRETS_KEY` → `degraded`，理由里带 503；配了 → `available`；
- `BROWSER_ENABLED=false` → `disabled`（不是故障）；
- 缺 `pypdf` / `python-docx` / `openpyxl` → 对应导入能力 `degraded`，理由里带 501；
- 缺 `python-docx` → `.docx` 预览 `degraded`，理由里带 422；
- `pytesseract` 在但缺 `pypdfium2`（或 `PIL` / 系统 `tesseract`）→ OCR `degraded`（只认图片不算「正常」）；
- `LDAP_ENABLED=false` → `disabled`；启用但缺配置 / 缺 `ldap3` → `degraded`；
- `OAUTH_LOGIN_ENABLED=false` → `disabled`；启用但缺端点 / client id / secret → `degraded`（登录 503）；
- OIDC 三项全空 → `disabled`；**只配了一部分** → `degraded`（JWT 登录 401，比完全没配更难排查）；
  三项齐全 → `available`（不探测 IdP 连通性）；
- `OTEL_ENABLED=false` → `disabled`；开着但没 endpoint / 没 exporter → `degraded`；
- `KNOWLEDGE_EMBEDDING_BACKEND` 为默认 `local-hash` → `available`；切到 `onnx` 但缺依赖 / 模型文件、
  或切到 `remote` 但缺配置 → `degraded`；未知后端名 → `degraded`（检索会 500）；
- 系统 PATH 里没有 `git` → `tools.git` `degraded`，理由带 501；
- `ARTIFACT_INDEX_ENABLED=false`（或 `ARTIFACT_FTS_ENABLED=false`）→ `disabled`；
  SQLite 没编 FTS5 → `degraded`（子串召回照常）；
- 探测抛异常 → 该项 `unknown`，整张表照常返回。

前端 `frontend/src/features/organization/RuntimeSettingsPanel.test.tsx`：

- 按四态渲染能力、原因与恢复方式；`disabled` 显示「已关闭」而不是「降级」；
- 接口失败 → 「降级状态加载失败」而不是空表；点重试后恢复正常列表。

## 10. 后续

1. ~~视觉回灌跳过时补结构化日志 + `workspace.image.skipped` 事件~~（已完成）；
2. ~~前端工具面板区分「空」与「加载失败」~~（已完成，见 §4.7）；
3. ~~技能回滚后核对实际生效技能~~（已完成：`inactive_skills`，见 §4.3）；
4. ~~重排降级透出到聊天路径~~（已完成：`knowledge.rerank.fallback`，见 §4.2）；
5. ~~登记项随新依赖增加~~（已完成：补 `knowledge.pdf_parse`、`knowledge.office_parse`、
   `knowledge.embedding`、`artifact.doc_preview`、`artifact.fulltext_index`、`tools.git`、
   `identity.ldap`、`identity.oauth`、`identity.oidc`、`observability.otlp` 十项）；
6. Temporal 适配层、执行器、终端未启用属 §4.8 的**显式拒绝**（503 / 501），
   不进本登记表——它们不是「降级运行」，而是「这个后端根本没被选中」。
