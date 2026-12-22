# 多 Agent 协作（团队与派发）

> 对标对象：Octop「多 Agent 协作（团队、任务分发）」（V1.0 Platform，提前到 V0.4 做）
> 状态：**已实现**（团队 CRUD、团队会话、成员清单注入、派发边界强制、界面）
> 目标版本：V0.4

## 1. 问题

单 Agent 覆盖不了「写 → 审 → 改」这种分工：把三段职责塞进一个系统提示词，
结果是每段都做得一般，而且上下文互相干扰。

平台其实已经有子代理（`spawn_subagent`）：协调者能把子任务派给另一个 Agent，
对方会派生一次完整子运行。缺的不是执行能力，而是**编排约束**：

- 协调者可以派给租户里任意 Agent——没有任何「这个团队只由这几个人组成」的边界；
- 协调者不知道每个成员擅长什么，只能靠名字猜；
- 「团队」在数据上不存在：没有地方记录「谁和谁合作、谁负责协调」。

## 2. 方案

### 2.1 团队 = 协调者 + 成员，不复制配置

`Team`（`teams` 表）只有名称、描述、`supervisor_agent_id`；
`TeamMember`（`team_members` 表）是 `(agent_id, role, description, position)`。

**不复制 Agent 的 system prompt / model**：成员改了自己的提示词，下一次派发自然生效；
复制进团队只会让两处配置漂移。团队记的是「关系」与「分工说明」。

约束（422）：

- 成员 1..8 个；协调者不能同时是成员（否则变成派活给自己）；
- 同一 Agent 不能重复入队；成员与协调者必须真实存在；
- 团队名在租户内唯一。

### 2.2 团队会话：普通会话 + 一个绑定

`conversations.team_id` 非空即团队会话。运行时的差别只有一处：
`AgentRuntime._respond` 把成员清单拼进系统提示词：

```text
你是团队「交付团队」的协调者。……
团队成员：
- 写手（agent_id=…；角色：写）：写手 的说明
把子任务用 spawn_subagent 派给最合适的成员；agent_id 只能从上面的列表里选。
每个成员只能看到你写的 task，看不到这段对话，所以 task 必须自包含。
```

「task 必须自包含」这句是刻意的：子运行有独立上下文，协调者若写「按刚才说的做」，
成员完全不知道「刚才」是什么。

### 2.3 边界在网关，不在提示词

提示词是建议，模型完全可以生成一个不在团队里的 `agent_id`。
所以 `ToolGateway._invoke` 在**授权阶段**（策略放行之后、审计与执行之前）检查：

```python
if tool_name == "spawn_subagent" and conversation.team_id:
    if arguments["agent_id"] not in member_agent_ids(team):
        raise AppError(POLICY_DENIED, "只能把任务派给团队成员", status_code=403)
```

放在授权阶段而不是执行阶段，是为了让失败表现为 **denied**（策略拒绝），
而不是「执行失败」——两者对调用方与审计的含义不同。

### 2.4 没有新的执行引擎

团队运行 = `POST /teams/{id}/runs`：没有 `conversation_id` 就新建团队会话，
然后把消息交给**现有的** `AgentRuntime.respond`。子代理、审批、流式、配额、
审计全部原样复用。

删除团队**不删会话**：历史对话照常可读，只是把 `team_id` 置空，不再注入清单。

### 2.5 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/teams` | 团队列表 |
| POST | `/teams` | 创建（名称 / 描述 / 协调者 / 成员） |
| GET | `/teams/{id}` | 详情（含成员名称与角色） |
| PATCH | `/teams/{id}` | 改名 / 描述 / 协调者 / 整体替换成员 |
| DELETE | `/teams/{id}` | 删除团队，解绑会话 |
| POST | `/teams/{id}/runs` | 给协调者发消息（自动建团队会话） |

写操作要 `write:agents`，读要 `read`；`team.created` / `team.updated` /
`team.deleted` / `team.run` 都写审计。

### 2.6 部署前提

协调者要能派活，必须先**注册** `spawn_subagent` 工具并给协调者放行：

```bash
curl -X POST .../tools -d '{"name":"spawn_subagent","description":"派给团队成员",
  "input_schema":{"type":"object","properties":{"agent_id":{"type":"string"},"task":{"type":"string"}},
  "required":["agent_id","task"],"additionalProperties":false}}'
curl -X POST .../policy-rules -d '{"agent_id":"<supervisor>","tool_name":"spawn_subagent","effect":"allow"}'
```

这是平台的 deny-by-default 规矩：团队只约束「能派给谁」，不改变「能不能派」。

## 3. 边界（不做什么）

- **不做消息级路由**。没有「按关键词自动选成员」；选人由协调者模型决定。
- **不做跨租户团队**。成员必须同租户（ORM 租户过滤保证）。
- 协调者可用 `spawn_subagent` 单独派工，或用 `spawn_subagents` 并行派工。执行人、独立评审人都必须在团队内。
- 子代理支持质量检查和定向重试，嵌套深度仍受子代理配置限制。
- **不做成员级工具配置**。工具授权仍是 Agent 维度，团队不覆盖。
- 批量派发受团队并发、运行次数、令牌数及成本预算约束，同时保留 API Key 配额。
- **不复制成员配置**（理由见 §2.1）。

## 4. 验证

`backend/tests/agents/test_teams.py` 覆盖团队、文件共享和验收流程。

- 创建 / 读取 / 列表；名称租户内唯一（409）；
- 校验：协调者当成员、成员重复、成员不存在、空成员列表都 422；
- 更新可改名与整体替换成员；
- 删除团队后会话保留且 `team_id` 置空；
- 跨租户访问 404；
- 团队运行：系统提示词含成员名称、id 与角色；`run.started` 带 `team_id`；
- 派发给成员：子运行执行、工具结果带成员 agent_id；
- 派发给非成员：**denied + `policy_denied`**，且不会派生运行。

## 5. 界面

侧栏「团队」页（`frontend/src/features/teams/TeamsPanel.tsx`）：

- 表格列名称 / 协调者 / 成员（名称 + 角色）；
- 新建 / 编辑弹窗：协调者单选，成员动态列表（Agent + 角色 + 擅长什么）；
- 从「发起协作」进入协作面板，可新建或打开最近 20 个会话。面板显示最新一轮的成员回复、共享文件与协调者交付；
- 没有 `write:agents` 时只读。

## 6. 配置团队共享工作区

新建团队会话时选择工作区。默认使用会话托管空间。选择「已授权的桌面目录」时，协调者和所有成员必须已获同一目录的授权。写入会直接修改本机文件，多个会话选择同一目录时能看到彼此的文件。目录授权发生变化后，访问时会重新核验。

两种空间都用相对路径和同一套工具。使用 `workspace.managed_list` 列目录、`workspace.managed_search` 搜索、`workspace.managed_read` 读取、`workspace.managed_write` 写入、`workspace.managed_edit` 替换唯一匹配的文本、`workspace.managed_run` 执行脚本、`workspace.managed_deliver` 生成可下载的产物。二进制文件可使用 Base64 传输。

在工具策略中按职责授权。协调者通常需要派工工具及 `workspace.managed_list`、`workspace.managed_read`。
撰稿成员可使用 `workspace.managed_write` 创建或覆盖 UTF-8 文件。若智能体绑定了工具白名单，还要在其中加入所需工具。
发起协作前请查看面板中的派工和写入权限。目录隔离、审批、模型工具绑定仍然有效。

托管模式下，普通会话按租户、调用凭据和智能体隔离。团队按租户、调用凭据、团队及会话隔离，协调者和直属成员共用同一个空间。
继续同一协作会话可以复用文件。新建会话将得到独立空间。每个文件最多 256 KiB，列举最多返回 500 项。
建议并行任务各自写入不同路径。同名文件以最后一次写入为准。桌面工作目录不会自动同步到托管存储。

| 后端 | 服务端配置 |
| --- | --- |
| 本地 | `WORKSPACE_STORAGE_BACKEND=local`，文件位于产物根目录的 `workspaces/` 下 |
| S3 或 COS | `WORKSPACE_STORAGE_BACKEND=s3`，沿用 `STORAGE_S3_*` 的端点、桶、区域及凭据 |
| WebDAV | `WORKSPACE_STORAGE_BACKEND=webdav`，沿用 `STORAGE_WEBDAV_*` 配置 |
| PostgreSQL | 设置 `WORKSPACE_DATABASE_URL=postgresql+psycopg://USER:PASSWORD@HOST/DB`，首次使用需有建表权限，表名为 `prism_workspace_files` |

数据库地址优先。以上配置均为空时沿用现有产物存储。切换存储不会迁移历史文件。配置更改后重启后端。

`workspace.managed_run` 需要单独授权，并要求执行器已启用、后端为 Docker 或 gVisor、网络为 none。
仅复制明确列出的文件到一次性离线沙箱，最多 64 个文件。列表须含 package.json。
只运行 build、check、test 三种 npm 脚本。默认丢弃沙箱文件。需要回写时，例如脚本生成 `/workspace/output/dist/index.html`，传入 `output: "dist/index.html"`。执行成功后仅回写该文件到工作区同名路径。执行前后均核验写权限，需要单独审批的写入不能通过此方式完成。

## 7. 验收与修改

面板通过 `POST /teams/{team_id}/sessions/{session_id}/dispatch` 提交任务。首次运行记录提交后返回 HTTP 202 和运行 ID。后台任务在当前服务进程运行，关闭面板不影响执行。运行期间面板每 650 毫秒读取一次协作状态。成员和协调者的公开正文分开显示，需整段审核的内容在审核通过后显示。等待审批时每两秒刷新一次。

协调者自行决定是否派工。单次派工完成或批量任务汇合后，原有执行循环会记录 `team.callback`，把结果传给协调者继续工作。没有子运行时面板会提示。后台任务依赖当前进程，重启服务不会自动重建派工队列。

在「工作区设置与团队记忆」中保存新会话的默认工作区和最多 4000 字的团队笔记。笔记按租户、团队和凭据隔离，后续运行会提供给协调者和成员。请勿存入密钥或隐私信息。清空后保存会删除笔记，历史消息仍会保留。

选择「持久化 Docker 项目」需要已启用的离线 Docker 或 gVisor 执行器及工作区写权限。每次执行使用新容器。上次成功保存的 `project` 文件恢复后，显式输入会覆盖同名文件。项目最多 4096 项、32 MiB，拒绝链接和特殊文件。并发更新发生冲突时保留先保存的版本。快照存入当前会话的数据库记录，不保留运行进程、容器系统或环境变量。交付文件仍需通过 `output` 显式回写。
查看成员结果与共享文件后可通过验收或填写意见退回。退回后意见会填入输入框，点击「继续协作」再发出。
验收决定记入审计日志。过期轮次、重复提交或仍有未成功子运行的交付无法通过验收。
