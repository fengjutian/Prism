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
  现状是英文 217 个、中文 271 个（217 个配对 + 54 个中文独有），英文独有 0 个。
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

## 边界（不做什么）

- **不做市场发布**。模板是随代码发布的内容，不是租户之间流通的商品。
  Octop 的「专家发布到市场」那一套依赖它的 workspace 抽象、用户体系与远端 portal，
  搬不动，也没有必要。
- **不做默认 Agent**。用户可以从模板里挑，但平台不替用户选一个。
- **不承诺内容质量**。这些角色定义来自社区，描述与正文没有经过我们的审校；
  用之前自己看一眼。
- **不改上游正文**。要改就改本仓库里的副本（上游更新时再同步），
  别在导入时做「智能改写」——那会让同步变成永远对不上的体力活。

## 验证

- `backend/tests/test_agent_templates.py`：24 条，覆盖
  目录加载（271 个 slug / 中文 271 / 英文 217）、语言不回落、中英 slug 配对、
  分类元数据与磁盘目录一致、文件头解析（坏文件显式报错）、截断策略、
  列表与筛选接口、详情接口、创建 Agent（落库 + 存 v1 + 写审计 + 权限）、
  超限截断的显式上报、默认上限下**没有模板需要截断**。
- 模板库自带的一致性检查也在同一文件里：每个模板都有名字、简介和正文，
  磁盘上的分类目录必须在 `divisions.json` 里有名字。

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
