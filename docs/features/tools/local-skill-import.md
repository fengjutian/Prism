# 本地技能文件导入

在「技能」页选取 UTF-8 Markdown 文件。管理员可导入形如 `SKILL.md` 的技能文档。YAML 文件头必须包含 `name`，可选 `description`，正文保存为技能指令。支持 BOM、CRLF、文件头之前的空行和 HTML 注释。

```markdown
---
name: summarize
description: 简明总结给定内容
---
先给出结论，再列出关键依据。
```

`POST /api/v1/skills/import` 接收 JSON `{"markdown":"..."}`，复用技能创建的权限、命名校验、租户范围以及同名冲突处理。导入只创建技能记录，现有 Agent 的绑定保持原样。需要**整包资源**、卸载或从市场安装时，看 [技能包与 SkillHub](skill-packages.md)。

## 技能管理

技能页可查看当前租户的技能及启用状态。管理员可启用或停用技能，已有绑定在停用时保留，执行时跳过该技能。有 `write:agents` 权限的用户可选择 Agent、勾选技能并保存，每个 Agent 最多绑定 20 个。页面复用原有技能列表、技能更新和 Agent 更新接口。

也可以在「Agent 管理」里编辑 Agent 时直接勾选技能：新建走 `POST /agents` 的 `skill_names`，编辑走同一个 `PATCH /agents/{id}`，保存后列表立即刷新。

文件头识别思路及 BOM 处理移植自 Octop 的 `src/octop/infra/utils/frontmatter.py`（`3935f843`）。本实现对缺失或非法元数据显式报错。

## Octop 许可

```text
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
```
