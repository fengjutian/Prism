# Agent 模板库

一批开箱即用的 **Agent 角色定义**：每个文件是一段 YAML 文件头（`name` / `description` /
`color` / `emoji` / `vibe`）+ 一份 Markdown 人格正文。正文直接当作 Agent 的 system prompt，
就得到一个「后端架构师」「营销策略师」这类专精角色。

## 来源与许可

内容来自 [agency-agents](https://github.com/msitarzewski/agency-agents)（MIT，见本目录 `LICENSE`）。
本项目只做搬运与目录化，**不修改正文**；本文件与 `LICENSE` 是上游要求随附的声明。

> Octop 那边也带了同一份库（`infra/agents/subagents/library/`），但它**没有把上游的
> LICENSE 一起拷进去**——我们补上了。

例外是 22 个模板：`library/zh|en/specialized/general-expert.md`、`library/zh|en/engineering/ops-engineer.md`，
以及 `library/zh/` 下 20 个工程 / 专项 / 学术 / 设计角色——这些是**从 Octop 的专家库搬来的**
（MIT），前两个按本平台改写、其余逐字搬运，来源与改动见 `library/OCTOP-EXPERTS-NOTICE.md`。

## 目录结构

```text
library/
  en/                      英文角色
    divisions.json         分类元数据（显示名 / 图标名 / 颜色）
    academic/*.md
    engineering/*.md
    ...
  zh/                      中文角色（同样 20 个分类，另有中文独有角色）
```

- **slug 取文件名**，不取文件头里的 `name`。这样中英两份文件天然配对：
  同一个 slug 在 `en/` 与 `zh/` 下是同一个角色的两种语言。
- 没有对应语言的角色**不回落**：请求 `zh` 时只有中文有文件的角色会出现（上游约定如此）。
- `divisions.json` 是分类的**唯一事实来源**：增删分类要同时改它与磁盘目录。

## 刷新方法

上游有更新时：

```bash
git clone https://github.com/msitarzewski/agency-agents /tmp/agency-agents
# 把 <locale>/<division>/*.md 与 <locale>/divisions.json 同步到 library/ 下对应位置
# 保留本目录的 LICENSE 与 README
```

同步后要跑 `backend/tests/agents/test_agent_templates.py`——它会检查每个文件的文件头是否合法、
slug 是否在中英文之间保持配对、分类目录与 `divisions.json` 是否一致。

## 怎么被用

模板本身不产生执行能力：用户要在「Agent 管理 → 从模板创建」里挑一个，
平台才会用它创建一个**真正的 Agent**（`agents` 表的一行），之后它跟手建的 Agent 完全一样。
详见 [docs/features/agents/agent-templates.md](../../../docs/features/agents/agent-templates.md)。
