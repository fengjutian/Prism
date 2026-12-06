# 内置 Office 文档技能（成品技能）

平台自带一个开箱即用的技能 `office-documents`：让 Agent 在隔离执行器里生成、修改、校验
Word / Excel / PowerPoint 文件，并把成品作为**产物**交付给用户；还能把文档渲染成页面图片，
让 Agent 自己核对版面。

这是从 Octop 移植过来的「成品技能」形态（Octop 那边叫 builtin skill，
源在 `infra/agents/builtin_skills/office-documents/`）。移植分三块：

| 块 | 本项目位置 | 说明 |
|---|---|---|
| 技能正文 | `backend/app/builtin_skills/office-documents/SKILL.md` | 提示词，按本平台改写（路径、工具、产物、诚实性规则） |
| 预览脚本 | `backend/app/builtin_skills/office-documents/scripts/render.py` | LibreOffice 转 PDF + Poppler 渲染 PNG，逻辑逐行沿用 |
| 执行环境 | `docker/executor-office/Dockerfile` | 本项目新增：把上面两样装进一个执行器镜像 |

## 开关：默认不开

内置 Office 能力**必须由运维显式开启**，配了 `EXECUTOR_OFFICE_IMAGE` 才出现：

```bash
# 1. 构建镜像（构建上下文是仓库根目录）
docker build -f docker/executor-office/Dockerfile -t open-agent-os/executor-office:1 .

# 2. backend/.env
EXECUTOR_OFFICE_IMAGE=open-agent-os/executor-office:1
EXECUTOR_ENABLED=true
EXECUTOR_TIMEOUT_SECONDS=300
```

`EXECUTOR_TIMEOUT_SECONDS` 要调大：LibreOffice 转 PDF 慢，默认 30 秒一定不够
（工具自身的超时是 300 秒，但真正生效的是这个全局值）。

**为什么默认不开**：`office.exec` 是一条「模型给命令、容器里执行」的通道。本平台一贯的规矩是
「注册工具 = 获得执行能力」，由有 `write:tools` 权限的人来开；平台自带一个默认开启的任意命令
执行入口，等于替所有租户默认开了一个。所以没配镜像就不注册工具、也不播种技能——
给模型一段没有对应工具的指令，只会让它反复尝试一个不存在的工具。

开启后，平台会做两件事：

- 给当前租户注册内置工具 `office.exec`（执行器类型，`runtime=shell`，镜像就是上面那个）；
- 播种内置技能 `office-documents`（`package_source=builtin:office-documents`）。

播种的时机：**服务启动时逐个租户补齐**（老租户也会拿到，不只是新租户），
以及 `POST /api/v1/tenants` 创建新租户时。跨租户播种会切到目标租户的上下文——
内置能力是租户作用域的行，查「是否已存在」和写入必须落在同一个租户。

## 技能默认停用

播种出来的技能 `enabled=false`。这跟 Octop 一致：`office-documents` 依赖执行器具备 Office 能力，
由管理员在「技能」页启用后，再绑到具体 Agent。技能页的启用开关是租户级的；Agent 的绑定关系
不受影响，停用期间绑定保留、执行时跳过该技能。

已存在的同名技能**不会被覆盖**：用户改过的正文、启用状态、Agent 绑定都原样保留
（播种只补缺失的那一个）。

## 怎么用

1. 在「技能」页启用 `office-documents`；
2. 在 Agent 编辑里勾选这个技能；
3. **在「工具策略」里放行 `office.exec`**——平台对工具调用是 deny-by-default，
   内置的 `office.exec` 也一样（只读的内建工具才有默认放行）。不放行的话每次调用都会被
   策略挡掉，模型看到的是「策略拒绝该工具调用」；
4. 对 Agent 说「做一份 XX 汇报的 PPT」，它会调 `office.exec` 写脚本、生成文件、渲染页面并交付。

容器内的约定（技能正文里写死了这三条，模型必须遵守）：

- 工作目录 `/workspace`，**只有 `/workspace` 和 `/tmp` 可写**（根文件系统只读）；
- 成品写进 `/workspace/output/`，才会被收集成产物（工具结果里的 `artifacts`，带 `artifact_id`），
  用户可直接下载；
- **每次调用都是新容器**，`/workspace` 不跨调用保留，所以一次调用要把「生成 + 校验 + 预览」做完。

要基于既有文件继续改，把产物 id 放进 `docx_id` / `xlsx_id` / `pptx_id` 之一，会只读挂载到
`/workspace/input/document.docx`、`/workspace/input/workbook.xlsx`、`/workspace/input/deck.pptx`。
挂载只认本租户登记过的产物，机制与 [执行器输入文件挂载](../execution/executor-input-mounts.md) 完全一致。

## 配套的任务型技能与模板

`office-documents` 只教「怎么在容器里读写文件」。**写什么、怎么分批、怎么核对**在另外两份
技能里，它们与 `office-documents` 同门控（都要 `EXECUTOR_OFFICE_IMAGE`），默认停用：

| 技能 | 管什么 | 文档 |
|---|---|---|
| `document-authoring` | 体裁与骨架、模板选择、分次续写（只追加）、校验三段、不把正文塞进聊天 | [document-authoring.md](../tasks/document-authoring.md) |
| `deck-authoring` | 大纲先行、母版版式索引、页面预算、原生图表、讲稿、一次只核 4 页 | [deck-authoring.md](../tasks/deck-authoring.md) |
| `market-research` | 拆问题、检索纪律、证据表、交叉验证、报告与检索说明 | [market-research.md](../tasks/market-research.md) |
| `chart-authoring` | 图型选择、JSON 规格、`render_chart.py` 渲染、把图挂进文档/幻灯片 | [visual-and-video.md](../tasks/visual-and-video.md) |

对应的专家包在 `backend/app/agent_templates/library/experts.json` 里
（`document-writer` / `deck-builder` / `market-analyst` / `visual-designer`），创建 Agent 时自动绑上上面这些技能，
用户不用自己去技能页找。

**模板是构建时生成的**：`docker/executor-office/templates/build_templates.py` 在镜像构建时
产出 `/opt/oaos/templates/docx/{report,proposal,weekly,minutes}.docx` 与
`/opt/oaos/templates/pptx/corp-16x9.pptx`。仓库里不存二进制——模板就是代码，
改字号/页边距/章节骨架都在 PR 里可评审。路径常量在
`backend/app/services/tooling/office_templates.py`，与技能正文、Dockerfile 三处由测试断言一致。

## 边界（不做什么）

- **不处理用户上传的原始 Office 文件**。上传件会被解析成文本注入上下文（见
  [聊天附件](../conversations/chat-attachments.md)），不是可编辑的文件；要基于上传件产出成品，只能按解析出的
  内容重新生成。
- **不假装做过目视检查**。预览依赖 LibreOffice + Poppler；缺了 `--check` 会明确报缺什么，
  技能正文要求此时只做「重新打开校验」，并如实说明版面没有目视核对过。
- **不接管执行器安全模型**。仍然禁网、只读根文件系统、非 root、资源上限、命令只来自模型参数
  且过 schema / 策略 / 审计。
- **不代替通用执行器工具**。`office.exec` 只是省掉「每个租户自己注册一个执行器工具」这一步；
  运维用别的镜像或别的工具名也完全可以，内置技能改成对应写法即可。

## 验证

- `backend/tests/skills/test_builtin_skills.py`：14 条，覆盖
  没配镜像时什么都不播种、配了镜像时技能与工具的字段（默认停用、`package_source`、
  `config.image`/`runtime`/`inputs`、config 里不许出现命令字段）、播种幂等且不覆盖用户改动、
  管理员停用的工具不会被重新建回来、新租户拿到能力、跨租户播种落在目标租户，
  以及**预览脚本路径在技能正文 / Dockerfile / 代码常量三处必须一致**这条契约。
- 渲染脚本本身也单测：非 Office 后缀报错、预览目录已存在时拒绝、
  `--check` 在缺渲染器时报缺什么、在齐备时说可用。

## Octop 许可

技能正文与预览脚本移植自 Octop `3935f843` 的
`src/octop/infra/agents/builtin_skills/office-documents/`。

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
