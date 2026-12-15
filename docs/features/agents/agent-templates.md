# Agent 模板目录（内置角色库）

两百多个**开箱即用的角色定义**：后端架构师、营销策略师、招聘专员、GIS 分析师……
挑一个，它就变成一个能直接对话的 Agent。

这是从 [agency-agents](https://github.com/msitarzewski/agency-agents) 搬来的内容库
（MIT，见 [许可](#许可)），Octop 那边也带了同一份库（`infra/agents/subagents/library/`）。

## 是什么

一个模板就是一份 Markdown 文件：

```markdown
---
name: 人类学家
description: 研究人类社会与文化的研究者…
color: blue
emoji: 🎓
vibe: 追问人类行为背后的结构性原因
---

# 人类学家 Agent 人格

你是一位**人类学家**，…
```

- **文件头**是元信息（名字、简介、颜色、图标、一句话气质）；
- **正文**就是 Agent 的 system prompt——创建出来即可用，不需要再改写。

## 来源与许可

内容来自 [agency-agents](https://github.com/msitarzewski/agency-agents)，
**MIT License，Copyright (c) 2025 AgentLand Contributors**，许可全文见
`backend/app/agent_templates/LICENSE`。

> Octop 把这份库拷进自己仓库时**没有把上游 LICENSE 一起带上**（只有一句 README）。
> 我们补上了——搬运内容要连许可一起搬，否则是在制造一个未来的法律问题。

本项目只搬运与目录化，**不修改正文**。

## 目录结构

```text
backend/app/agent_templates/
  LICENSE                      上游 MIT 许可
  README.md                    来源与刷新方法
  library/
    en/divisions.json          分类元数据（显示名 / 图标 / 颜色）
    en/<division>/*.md         英文角色定义
    zh/divisions.json
    zh/<division>/*.md         中文角色定义
```

三条约定（与上游一致）：

- **slug 取文件名**，不取文件头里的 `name`——这样中英两份文件天然配对，
  同一个 slug 是同一个角色的两种语言。
- **没有对应语言就不回落**：请求中文时，只有中文有文件的角色会出现。
  现状是英文 223 个、中文 297 个（223 个配对 + 74 个中文独有），英文独有 0 个。
  其中 271 个来自 agency-agents，另外 22 个是从 Octop 搬来的默认专家（见
  [从 Octop 搬来的默认专家](#从-octop-搬来的默认专家)）。
- `divisions.json` 是分类的**唯一事实来源**：中文 19 个分类、英文 16 个。

## 怎么用

**界面**：「Agent 管理 → 从模板创建」。左侧按分类与关键字挑角色，右侧看简介与气质，
填个名字（或用模板名），点「创建」。创建完直接打开编辑器，接着绑技能、改模型都随你。

**接口**：

| 接口 | 说明 |
|---|---|
| `GET /api/v1/agent-templates?locale=zh&division=&q=` | 列表 + 分类（列表项不含正文） |
| `GET /api/v1/agent-templates/{slug}?locale=zh` | 详情（含正文，用于预览） |
| `POST /api/v1/agent-templates/{slug}/instantiate` | 按模板创建 Agent（需 `write:agents`） |

创建请求体可覆盖 `name` / `description` / `model`，并带上 `skill_names` / `secret_names`：

```bash
curl -X POST http://localhost:8000/api/v1/agent-templates/academic-anthropologist/instantiate \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"locale":"zh"}'
```

## 与 Octop 的差别：创建时 vs 运行时

Octop 的 `SubagentCatalog` 是给 `spawn_subagent` 用的**运行时目录**：派活时按 slug 现找，
不落库。我们把它做成**创建时的模板**——用户挑一个，平台在 `agents` 表里创建**一行真正的 Agent**。

好处是治理链不用开旁路：

- 创建出来的就是普通 Agent：可编辑、可存版本、可绑技能与凭据、可被 `spawn_subagent` 派活；
- 模板**不产生任何执行能力**——没有 Agent 就没有对话、没有工具调用；
- 版本、审计、权限全部复用现成的那套（创建走的是和 `POST /agents` 一样的路径：存 v1 + 写审计）。

代价是多了一步「创建」：Octop 那边可以随时按 slug 派活，我们得先把它变成 Agent。
对这个平台来说这笔交换划算——我们没有「运行时目录」的概念，引入它反而要多一套生命周期。

## Octop 的「专家」不是我们这种模板——差距在这里

> 这一节是 2026-12-02 逐文件核对 Octop 副本后的结论，纠正了此前「专家 = 角色 prompt」
> 的理解。**Octop 的 Expert 是一个带 manifest 的工作区目录，不是一段 prompt。**

两边的东西根本不是同一个物种：

| | Octop 专家 | 我们的模板 |
|---|---|---|
| 单元形态 | **目录**：`manifest.json` + `SOUL.md` + `IDENTITY.md` | **单个 md**：YAML 头 + 正文 |
| 元数据 | manifest 里双语 label / description / welcome_message / icon_name / color / scene | YAML 头里的 name / description / color / emoji / vibe |
| 快捷提示 | `quick_prompts[]`（标题 + 描述 + 预填 prompt + 图标颜色） | **没有** |
| 任务示例 | `task_examples`（中英各一组自然语言定时任务范例） | **没有** |
| 捆绑技能 | 目录下 `skills/<slug>/SKILL.md`，随专家一起种进工作区 | 只能事后手动绑 `skill_names` |
| 捆绑子代理 | 目录下 `agents/*.md`，随专家一起种进工作区 | **没有**（`spawn_subagent` 派的是已存在的 Agent） |
| 头像 | `avatar.py` 按 expert_id 解析内置头像 URL / 场景头像 | 只有 emoji |
| 落地形态 | 种成一个**工作区**（目录树 + manifest），运行时按 slug 找 | 落成 `agents` 表的**一行记录** |

Octop 内置专家目录 `infra/agents/experts/library/` 里只有 3 个专家
（`default` / `ops-engineer` / `tencent-cvm-ops`），但每个都是完整工作区：

```text
experts/library/ops-engineer/
  manifest.json    5.8 KB  双语元数据 + 6 条 quick_prompts + task_examples
  SOUL.md          3.0 KB  人格正文
  IDENTITY.md      1.7 KB  身份设定
```

**关键区分**：Octop 的「专家」有两套东西，容易混。

1. `infra/agents/experts/`（11 个文件、约 4.4k 行 Python）——专家**机制**：
   manifest 解析、头像、发布快照、SkillHub 市场、默认 Agent 引导。
2. `infra/agents/subagents/library/`（271 个角色、约 14k 行）——`agency-agents` 角色库。
   **这份我们已经搬了**（`backend/app/agent_templates/library/`，271 个 zh + 217 个 en），
   另从 Octop 专家库补了 22 个默认专家。

所以「Octop 的专家」不是我们没搬的内容库——内容库早搬了。真正没做的是
**第 1 套：把角色升级成「带技能、带子代理、带快捷提示、带欢迎语的工作区包」的那层机制**。

## 这层机制值不值得做

我们此前写的「不做市场发布 / 不做默认 Agent」，理由是「依赖 Octop 的 workspace 抽象与用户体系，搬不动」。
**这个理由只对「发布到市场」成立，对「专家包」不成立。** 逐条看：

> 2026-12 产品决定：「专家头像」与「市场发布」转为要做，已分别立项为 V1.1 / V1.2，
> 见 [planned-backlog.md](../planning/planned-backlog.md) §3、§5。下表保留当时的判断作为背景。

| Octop 机制 | 我们的现状 | 能不能做 | 结论 |
|---|---|---|---|
| manifest 元数据（双语 label / welcome / icon / color） | 模板头有 name / description / color / emoji，**无 welcome_message / quick_prompts / task_examples** | 能：模板库加一个同级的 manifest.json，读取逻辑十几行 | **值得做**——quick_prompts 是聊天页直接能用的东西 |
| 捆绑技能 `skills/` | 已有技能包机制（`skill_package.py`，整包 zip 安装） | 能：模板自带技能清单，创建时一并装 | **值得做**——用户挑一个「运维专家」却要自己找技能，体验是断的 |
| 捆绑子代理 `agents/` | `spawn_subagent` 派的是已存在的 Agent | 能：模板声明子代理，创建时一起建 | 可做，但要看子代理创建是否值得暴露给用户 |
| 头像 `avatar.py` | 只有 emoji | 能：复用存储后端与魔数校验 | **已立项**（V1.1，见计划清单 §3） |
| 发布到市场 `publish.py` | 已有技能包市场 + 插件市场 | 能：包格式 + 签名 + 安装记录 | **已立项**（V1.2，见计划清单 §5） |
| 默认 Agent `default_agent.py` | 无 | 能：新建用户自动建一个 Agent | **可选**——和「新建 Agent 默认模型」是一类需求 |

**优先级建议**：`quick_prompts` + `welcome_message`（改模板库格式 + 聊天页渲染）
→ 模板自带技能清单（复用现成技能包安装）
→ 子代理捆绑（价值最大但改动面也最大）。
前三步都不需要引入 Octop 的 workspace 抽象。

## 已实现：专家包机制

上面那张表里「值得做」的三项已经落地。落法与 Octop 不同，但解决的是同一个问题。

### 元数据怎么存

模板库根目录多了一个 `experts.json`，键是模板 slug：

```json
{
  "experts": {
    "agents-orchestrator": {
      "welcome_message": "我是你的流程指挥家……",
      "quick_prompts": [{"title": "拆解一个需求", "prompt": "帮我把这个需求拆成……"}],
      "task_examples": ["每天 09:00 汇总昨日提交……"],
      "skills": ["git"],
      "tools": ["git.status", "git.diff"],
      "subagents": [{"name": "需求拆解员", "description": "……", "system_prompt": "……"}]
    }
  }
}
```

- **语言无关**：中英模板共用同一份，所以只放在根目录而不是每个 locale 一份。
- **可选**：没配的模板 `expert` 就是 `None`，不是一个全空的壳。
- **元数据随模板落到 Agent 行**：`welcome_message` / `quick_prompts` 存在 `agents` 表的新列上，
  创建之后就是 Agent 自己的属性，用户可以改。
- **不进版本快照**：欢迎语与快捷提示是**呈现层**的东西，回滚配置不该把它们带回旧状态
  ——和 `secret_names`、工具授权不进快照是同一个道理。

### 捆绑技能怎么落地

模板声明 `skills`，创建 Agent 时**自动绑上**（技能必须已存在）。
捆绑的技能不存在时**跳过绑定而不是报错**：内置技能默认停用、还依赖配置门控，
让模板里的一个名字把整个创建搞失败，是把内容库的假设强加给运行环境。
跳过的技能会记日志，用户创建后仍可手动绑。

### 捆绑子代理怎么落地

Octop 的子代理是工作区里的 `agents/*.md`，运行时现找。我们把它落库——
每个捆绑子代理创建成**一行普通的 Agent**：

- 因此版本、审计、租户隔离、`spawn_subagent` 派活全都自动生效；
- 名字要避开租户内已有的 Agent：主 Agent 用模板默认名时自动加后缀
  （`智能体指挥家` → `智能体指挥家-2`），**用户显式指定的名字不改**；
- 子代理名基于主 Agent 的最终名，同样去重。

> 去重必须同时看「数据库里已有的」和「本次已经建出来的」：同一事务里刚 `add`
> 的行还没 flush，SQL 查不到它——只查数据库会让两次创建同名模板时建出重名的子代理。

### 默认 Agent

搬了 Octop `default_agent.py` 的**按需创建**那一半：
用户**一个 Agent 都没有**时，用 `agents-orchestrator`（智能体指挥家）建一个。

- 触发点是 **`GET /api/v1/agents?ensure_default=true`**，前端工作区首屏加载时带上这个参数。
  **必须显式传参才建**——GET 不该隐式创建资源，而且「这个租户一个 Agent 都没有」
  是租户隔离要断言的事实，无条件建会把空租户变成非空。
- **建不出来不报错**：默认 Agent 是锦上添花，不是进工作区的前提。
  模板缺失、正文超限、租户建 Agent 被拒，都只记日志。
- **默认协调者连带创建捆绑子代理**：`agents-orchestrator` 的需求拆解员和风险审查员
  会一起落库，否则默认 Agent 虽然提示词要求派活，运行时却没有真实可派的成员。

### 一键安装默认专家

「Agent 管理 → 添加默认专家」把模板库里标了 `default_expert` 的模板一次装进当前租户
（当前 22 个，见 [从 Octop 搬来的默认专家](#从-octop-搬来的默认专家)）。

- **名单只在数据里**：哪些算默认专家由 `experts.json` 的 `default_expert` 决定，
  接口（`POST /agent-templates/install-defaults`）和前端都不维护第二份清单。
- **幂等**：按 Agent 名字跳过已存在的，所以重复点是「补齐」，不会造出 `运维工程师 Ops-2`；
  已存在的同名 Agent 一律不动——用户可能改过它。
- **不连带建捆绑子代理**：一次装 22 个专家已经够多，再给每个塞几个子 Agent 会把工作区淹掉。
- 每个新建的 Agent 都存 v1、写审计，与单个模板创建走同一条路径。


## 从 Octop 搬来的默认专家

Octop 的默认专家库在 `src/octop/infra/agents/experts/library/`。**本仓库里的 `Octop/` 副本只有
3 个专家（`3935f843`），完整库在本地检出的 `d509b171` 里共 45 个**——批量搬运用的是后者。
最终搬了 22 个：2 个手写改写、20 个整批搬运。

| 本仓库模板 | 来源 | 关键内容 |
|---|---|---|
| `general-expert`（通用专家） | `default/` 的 `AGENTS.md` + `manifest.json` | 6 条快捷提示（开始任务 / 先做计划 / 分析情况 / 直接产出 / 优化内容 / 记住偏好）、3 条任务范例 |
| `ops-engineer`（运维工程师 Ops） | `ops-engineer/` 的 `SOUL.md` + `IDENTITY.md` + `manifest.json` | 6 条快捷提示（K8s / Docker / 磁盘内存 / 服务端口 / 网络 / 写脚本）、6 条任务范例、捆绑技能 `debug` + `incident-response` + `deploy-checklist` |
| 13 个工程角色：`code-review-expert`、`backend-engineer`、`frontend-engineer`、`fullstack-engineer`、`database-engineer`、`devops-sre-engineer`、`performance-engineer`、`security-engineer`、`software-architect`、`software-test-engineer`、`android-developer`、`desktop-client-engineer`、`website-replication-expert` | 各自的 `manifest.json` + `SOUL.md` | 每个 3–6 条快捷提示 + 3–6 条任务范例，正文逐字搬运 |
| 5 个专项角色：`technology-research`、`english-expert`、`novel-writing-expert`、`historical-fiction-novelist`、`publishing-fiction-proofreader` | 同上 | 同上 |
| `biology-genetics-expert`（学术）、`visio-expert`（设计） | 同上 | 同上 |

在「Agent 管理」里有两个入口：**添加默认专家**一次装齐这 22 个（幂等，已装过的跳过）；
**从模板创建**按分类单选——工程 13 个进「工程」，专项 5 个进「专项」，遗传学进「学术」，Visio 进「设计」。
后端把模板目录缓存在进程内，**换上新模板要重启后端**才会出现。

前两个的正文**按本平台改写**，不是逐字照抄：

- `default/AGENTS.md` 里的 `memory_save`、`octop-memory`、`skills/<slug>/`、`agents/<slug>.md`
  等 Octop 工作区约定，本平台没有对应物，换成了「对话上下文、已挂载技能与知识库」；
- `ops-engineer/SOUL.md` 的 `[AUTOPILOT]`、`[Terminal context]` 与界面「执行到终端」按钮
  同样不存在，删掉；改成说明本平台终端只放行只读白名单命令（`pwd` / `ls` / `cat` / `grep` / `df` / `du` 等），
  写操作要用户在自己机器上跑。不写这句，专家会教用户去点一个不存在的按钮。

后 20 个是**逐字搬运**，只补了 YAML 头（名字 / 简介 / 颜色取自 manifest，emoji 与 vibe 是本仓库补的）。
它们只有中文正文，所以英文界面看不到——和已有的 54 个中文独有角色同一套约定。

**其余 23 个没搬**，原因三类（完整清单见 notice）：

- 依赖本仓库没有的 SkillHub 技能（`tencent-cvm-ops`、`cvm-ai-doctor`、`wechat-ops`、
  `stock-assistant`、`office-automation` 等）——只搬提示词会得到声称能查云监控、实际什么也查不了的专家；
- `engineering` / `design` 是按分类组织的技能包入口，它们捆绑的技能本仓库已有独立技能目录；
- `product-manager` 与本仓库已有同名模板重复，`multi-agent-orchestrator` 引用 Octop 的
  `subagents/library/` 路径且与本仓库的 `agents-orchestrator` 重复。

元数据放在 `library/experts.json`，中英模板共用一份（专家元数据是语言无关的，
机制上就如此）。来源、改动、未搬清单与 MIT 许可全文见
`backend/app/agent_templates/library/OCTOP-EXPERTS-NOTICE.md`。

## 超长正文会被截断（但现在走不到这条路）

`Agent.system_prompt` 的上限**不写死**：`settings.system_prompt_limit` 由
`AGENT_SYSTEM_PROMPT_MAX_CHARS`（默认 48000）与上下文预算派生，DTO 校验、
模板截断、前端输入框读的是同一个值。

上限从 20000 放宽到 48000 之后，**这批模板一个都不需要截断**（最长 34480 字符）——
截断机制保留作兜底，不是常规路径。

为什么还要留着兜底：system prompt 超限的 Agent 创建出来之后**连编辑都会 422**
（前端输入框和 PATCH 的 DTO 是同一个上限）——那是个连修都修不了的坏数据。
所以真截断时必须在响应里说明（`truncated: true` + `system_prompt_max_chars`），
不能悄悄丢内容。

## 边界（本版不做什么）

- **市场发布**：本版模板随代码发布，不在租户之间流通；已立项为 V1.2，
  见 [planned-backlog.md](../planning/planned-backlog.md) §5（打包 / 签名 / 安装 / 升级）。
- **专家头像**：本版 emoji 已够用；已立项为 V1.1，见
  [planned-backlog.md](../planning/planned-backlog.md) §3（PNG/JPEG/WebP + emoji 回退）。
- **不承诺内容质量**。这些角色定义来自社区，描述与正文没有经过我们的审校；
  用之前自己看一眼。
- **不改上游正文**。要改就改本仓库里的副本（上游更新时再同步），
  别在导入时做「智能改写」——那会让同步变成永远对不上的体力活。

## 验证

- `backend/tests/agents/test_agent_templates.py`：24 条，覆盖
  目录加载（297 个 slug / 中文 297 / 英文 223）、语言不回落、中英 slug 配对、
  分类元数据与磁盘目录一致、文件头解析（坏文件显式报错）、截断策略、
  列表与筛选接口、详情接口、创建 Agent（落库 + 存 v1 + 写审计 + 权限）、
  超限截断的显式上报、默认上限下**没有模板需要截断**。
- 模板库自带的一致性检查也在同一文件里：每个模板都有名字、简介和正文，
  磁盘上的分类目录必须在 `divisions.json` 里有名字。
- `backend/tests/agents/test_expert_meta.py`：覆盖专家机制——
  元数据解析（缺文件 / 坏文件 / 缺半边的快捷提示 / 全空条目丢弃 / 数量上限）、
  元数据跨语言共用、创建时欢迎语与快捷提示落库、
  捆绑子代理连带创建与**名字去重**（两次建同名模板不撞名）、
  捆绑技能存在则绑定 / 不存在则跳过且不阻塞创建、
  默认 Agent 的按需创建（空租户建一个、已有 Agent 不建、不重复建、
  建失败不阻塞列表接口）、**一键安装默认专家**（装齐全部 22 个、再点一次不重复装）、
  从 Octop 搬来的 22 个模板与元数据齐备、
  它们捆绑的技能在内置技能目录里真实存在，以及 `experts.json` 里引用的 slug 都真实存在。

## 许可

```text
MIT License

Copyright (c) 2025 AgentLand Contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
