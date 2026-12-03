# 从 Octop 搬来的默认专家

`library/{zh,en}/specialized/general-expert.md` 与 `library/{zh,en}/engineering/ops-engineer.md`
这两组模板不是 agency-agents 的内容，而是从 Octop 3935f843 的
`src/octop/infra/agents/experts/library/` 搬来的：

| 本仓库模板 | Octop 源文件 | 改动 |
|---|---|---|
| `specialized/general-expert` | `default/manifest.json` + `default/AGENTS.md` | 正文按本平台改写：去掉 `memory_save` / `octop-memory` / 工作区文件树等 Octop 专有说法，换成「对话上下文、已挂载技能与知识库」 |
| `engineering/ops-engineer` | `ops-engineer/manifest.json` + `SOUL.md` + `IDENTITY.md` | 两份正文合并成一份；去掉 `[AUTOPILOT]`、`[Terminal context]`、界面「执行到终端」按钮等本平台没有的约定，补上本平台终端只放行只读白名单这一事实 |

元数据在 `library/experts.json`：欢迎语、快捷提示、任务范例均取自对应 `manifest.json`；
中英模板共用同一份（机制如此，见 `app/services/expert_meta.py`）。

**同步注意**：这两个 slug 不在上游 agency-agents 里。刷新模板库时不要用整目录覆盖，
否则会把它们删掉；`backend/tests/test_expert_meta.py::test_octop_default_experts_are_ported`
会在缺失时报错。

Octop 内置专家目录里还有第三个 `tencent-cvm-ops`，**没有搬**：它依赖
`tencentcloud-infra` 与 `cvm-ai-doctor` 两个 SkillHub 技能和一套 CVM runbook，
本仓库都没有。搬过来只会得到一个会声称自己能查云监控、实际查不了的专家。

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
