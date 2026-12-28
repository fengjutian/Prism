# 从 Octop 搬来的默认专家

`library/` 里有 22 个模板不是 agency-agents 的内容，而是从 Octop 的专家库搬来的。
Octop 的专家目录（`src/octop/infra/agents/experts/library/`）在这一仓库的 `Octop/` 副本里只有
3 个（`3935f843`），完整库在本地检出的 `d509b171` 里共 45 个——批量搬运用的是后者。

| 本仓库模板 | 来源 | 改动 |
|---|---|---|
| `zh+en/specialized/general-expert` | `default/manifest.json` + `default/AGENTS.md` | 正文按本平台改写：去掉 `memory_save` / `octop-memory` / 工作区文件树等 Octop 专有说法 |
| `zh+en/engineering/ops-engineer` | `ops-engineer/manifest.json` + `SOUL.md` + `IDENTITY.md` | SOUL 与 IDENTITY 合并；去掉 `[AUTOPILOT]`、`[Terminal context]`、界面「执行到终端」按钮等本平台没有的约定，补上本平台终端只放行只读白名单这一事实 |
| `zh/engineering/` 下 13 个：`code-review-expert`、`backend-engineer`、`frontend-engineer`、`fullstack-engineer`、`database-engineer`、`devops-sre-engineer`、`performance-engineer`、`security-engineer`、`software-architect`、`software-test-engineer`、`android-developer`、`desktop-client-engineer`、`website-replication-expert` | 各自的 `manifest.json` + `SOUL.md`（`d509b171`） | **正文逐字搬运**，只生成 YAML 头（名字 / 简介 / 颜色取自 manifest，emoji 与 vibe 由本仓库补） |
| `zh/specialized/` 下 5 个：`technology-research`、`english-expert`、`novel-writing-expert`、`historical-fiction-novelist`、`publishing-fiction-proofreader` | 同上 | 同上 |
| `zh/academic/biology-genetics-expert`、`zh/design/visio-expert` | 同上 | 同上 |

元数据在 `library/experts.json`：欢迎语、快捷提示、任务范例均取自对应 `manifest.json` 的
`zh` 字段；中英模板共用同一份（机制如此，见 `app/services/agents/catalog/expert_meta.py`）。

这 22 个里只有前两个有英文正文（本仓库自己写的），其余来自中文库，**英文界面看不到**
——和已有的 54 个中文独有角色是同一套约定：没有对应语言就不回落。

**同步注意**：这些 slug 不在上游 agency-agents 里。刷新模板库时不要用整目录覆盖，
否则会把它们删掉；`backend/tests/agents/test_expert_meta.py::test_octop_default_experts_are_ported`
会在缺失时报错。

## 没有搬的

Octop 专家库里其余 23 个没搬，原因分三类：

- **依赖外部技能包**：`tencent-cvm-ops`、`cvm-ai-doctor`、`cvm-cluster-doctor`、
  `tencentcloud-api`、`wechat-ops`、`stock-assistant`、`news-trend`、`meituan-living-assistant`、
  `karpathy-knowledge-base`、`office-automation`、`presentation-expert`、`superpowers-methodology`、
  `ai-coding-coach`、`ai-safety-guardian`、`productivity`、`business-operations`、
  `clinical-learning-subscription`、`cowork-plugin-management`、`novel-analysis-expert`
  ——只搬提示词会得到一个声称能查云监控 / 发公众号、实际什么也干不了的专家。
- **整包场景**：`engineering`、`design` 两个是按分类组织的技能包入口（正文是英文），
  它们捆绑的技能本仓库已有独立技能目录，重复搬运只会造成两份事实来源。
- **与已有内容重复**：`product-manager`（本仓库已有同名模板）、`multi-agent-orchestrator`
  （正文引用 Octop 的 `subagents/library/` 路径与本仓库的 `agents-orchestrator` 重复）。

## Octop 许可

MIT License

Copyright (c) 2026 Octop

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
