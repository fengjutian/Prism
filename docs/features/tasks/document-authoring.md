# 写文档任务（Word 长文 / 企业文档）

> 对标对象：Octop `office-documents` 成品技能；企业公文 / 方案 / 周报 / 会议纪要的写作约定
> 状态：**P0 已实现，P1 已补**（技能正文 + 4 套 docx 模板 + 专家包；上传附件落产物、章节级变更说明、`visually_reviewed` 事件判定已实现，见文末）
> 目标版本：V1.3 P0
> 关联：[enterprise-tasks.md](enterprise-tasks.md)（总纲）、
> [office-documents-skill.md](../tools/office-documents-skill.md)（现有执行能力）、
> [doc-preview.md](../execution/doc-preview.md)（产物预览）、
> [chat-attachments.md](../conversations/chat-attachments.md)（上传件解析）、
> [executor-input-mounts.md](../execution/executor-input-mounts.md)（改既有文件）

## 1. 问题

「写一份 XX 文档」现在能跑通：模型调 `office.exec`，写一段 python-docx 脚本，产物落进
`/workspace/output/`，用户下载。跑通不等于能用，实际交付会撞上五个具体问题。

1. **长文写不完**。`MODEL_MAX_OUTPUT_TOKENS` 默认 2048（`backend/app/core/config.py:362`）。
   一份 3000 字的中文文档大约 4000+ token，**一次回复物理上装不下**。模型会做两件事之一：
   缩写（交付一个内容不全的文档），或者分几次回消息（但容器每次调用都是新的，
   `/workspace` 不保留，第二段根本接不上第一段）。
2. **版式完全即兴**。现在只有 `office-documents` 一条技能，正文教的是「怎么用 python-docx」，
   没有教「企业文档长什么样」。字号、行距、标题层级、页眉页脚、封面，每次都由模型现编。
3. **上传件不能当原稿**。用户上传一份现有 Word「在这上面改」，附件会被解析成纯文本注入上下文
   （`_MAX_ATTACHMENT_CHARS = 12000`，`services/conversations/chat_attachments.py:20`），
   而且上限 1 MB / 3 个（`schemas/dto.py`）。**原件本身不落产物**，所以没有 `docx_id` 可以挂载——
   模型只能在原文文本上「重新生成一份」，版式、批注、修订全部丢失。
4. **改稿没有增量语义**。「把第三段改短一点」在现状下等于重写整篇：模型没有「上一版文件」，
   只有历史消息里的文字。改完无法回答「和上一版比改了哪几处」。
5. **校验只能靠嘴**。渲染脚本能把文档转成 PNG，但「模型到底看没看见」没有任何记录。
   技能正文要求诚实（`backend/app/builtin_skills/office-documents/SKILL.md:28`），
   但诚实与否是措辞问题，不是可验证事实。

## 2. 根因

### 2.1 交付物是文件，但模型的默认动作是「回消息」

模型的训练目标是把答案写进回复里。而这个任务的正确形态是：**内容写进文件，回复只写「文件在哪、
满足什么规格、哪里没做到」**。这两件事在提示词层面可以要求，在工程层面必须由结构保证——
否则模型一旦遇到「输出太长」，第一反应永远是压缩内容，而不是分段落盘。

### 2.2 缺两层：体裁层与模板层

`office-documents` 是**工具契约**层（怎么调 python-docx、产物写到哪、挂载路径是什么）。
它刻意不回答「周报应该有几个部分」「方案要不要写风险」。缺的那层是**体裁层**：
结构模板 + 措辞约定 + 读者假设。

把两层混在一份技能里，会导致一个具体后果：想改「周报的写法」就得改工具契约那段，
而工具契约是跨体裁复用的，改一次影响所有任务。

### 2.3 改稿通道错位：能改产物，不能改上传件

平台其实**已经有**改稿闭环的两半，只是没接上：

- 产物可以挂载进容器改（`services/tooling/office/shared/execution.py:40` 的 `docx_id` / `xlsx_id` / `pptx_id`，
  只读挂载到 `/workspace/input/`）；
- 会话消息可以带 `artifact_ids`（最多 5 个，`schemas/dto.py`），
  可以把上一轮的产物再拉回本轮接着改（`chat_attachments.py:52`）。

真正断掉的是**用户手上的文件**：上传件走「解析成文本」这条路，不落产物，
于是永远拿不到 `docx_id`。这不是缺能力，是两条通道各走各的。

## 3. 方案

### 3.1 技能拆成两层

| 层 | 技能名 | 内容 | 门控 |
|---|---|---|---|
| 体裁层 | `document-authoring` | 体裁清单、结构骨架、篇幅预算、措辞约定、交付契约、自检项 | 依赖 `office-documents` 可用（同一个 `EXECUTOR_OFFICE_IMAGE` 开关） |
| 工具层 | `office-documents` | 容器约定、三种格式的读写方式、预览脚本、输入挂载 | 不变（已有） |

**为什么不合并**：工具层是四个任务（文档 / PPT / Excel / 后续图表）共用的，
体裁层只服务文档任务。分开后，`deck-authoring` 复用同一份工具层，
只需要自己的体裁层。

播种沿用现有机制（`services/skills_catalog/builtin_skills.py:131`）：默认停用、
按配置门控、已存在不覆盖。`BUILTIN_REQUIREMENTS` 里给 `document-authoring` 加
`executor_office_image` 这一条，和 `office-documents` 同门控——没有 Office 镜像时，
给模型一段「写文档」的指令只会让它反复调一个不存在的工具。

### 3.2 先定结构，再写正文

体裁层技能的第一条硬规则：**先输出一份结构，再按结构写**。

```text
1. 判断体裁（周报 / 方案 / 纪要 / 白皮书 / 说明书 / 复盘）
2. 给出章节骨架 + 每章字数预算 + 读者与用途（一句话）
3. 用户确认或直接开工（默认开工，只在体裁不明时问）
4. 按「每次调用写 1–3 章」落盘，续写见 §3.3
```

**为什么骨架不落成产物**：骨架是一次性的中间物，落成文件会让产物列表里多出
「outline.docx」这种用户不会下载的东西。骨架放在回复里，用户能看见、能拦。

### 3.3 续写协议（解决 2048 token 与「容器不保留」的冲突）

核心矛盾：模型一次写不完，容器一次留不住。解法是**把上一版文件带进下一次调用**：

```text
第 1 次：Document(template) → 写封面 + 第 1–2 章 → save(/workspace/output/report.docx)
         → 产物 A（docx_id = A）
第 2 次：docx_id=A 挂载到 /workspace/input/document.docx
         → 复制到 /workspace/output/report.docx → 追加第 3–4 章 → 重新渲染 → 产物 B
第 n 次：…直到章节写完
交付：最后一个产物 + 一句「共 N 章、M 字、哪几章是最后补的」
```

四条配套规则，写进技能正文：

1. **每次调用只追加，不重写**。重写会丢掉前几次的排版结果，也会让「第 3 章」这种指令失效。
2. **挂载是只读的**，必须先 `cp` 到 `/workspace/output/` 再改
   （`office-documents` 技能正文已有这条，`SKILL.md:77`）。
3. **每章写完就存**。不要攒到最后一次调用——容器一旦超时（`EXECUTOR_TIMEOUT_SECONDS`
   默认 30 秒，`config.py:608`），攒的内容全部丢失。
4. **章节号写进文件名或页眉**（可选）。多轮之后模型容易忘记「写到第几章」，
   交付前要求它读回标题统计一次章节数。

**超时是真实风险**：LibreOffice 转 PDF 慢，Office 镜像文档要求把
`EXECUTOR_TIMEOUT_SECONDS` 调到 300（见 [office-documents-skill.md](../tools/office-documents-skill.md) §「开关」）。
续写让调用次数变多，这个值必须跟着调大，否则每轮都超时。

### 3.4 模板：从空文档到「有母版」

企业文档的版式不该由模型决定。模板放在镜像里（内置）或技能包里（自定义），
理由与现状一致：内置技能的资源由镜像提供，平台不持有副本，也就没有「副本过期」问题
（`builtin_skills.py:16` 的说明）。

```text
/opt/oaos/templates/docx/
  report/      季度/年度报告：封面 + 目录位 + 页眉页脚 + 标题 1–3 级样式
  proposal/    方案：问题 / 目标 / 方案 / 计划 / 风险 / 附录
  weekly/      周报：本周完成 / 数据 / 问题 / 下周计划（单页优先）
  minutes/     会议纪要：议题 / 结论 / 待办（表格为主）
```

三种使用方式，按可靠性排序：

| 方式 | 做法 | 取舍 |
|---|---|---|
| **继承样式**（首选） | `Document("/opt/oaos/templates/docx/report/base.docx")`，只用模板里定义好的样式名（`Heading 1`、`Body Text`），不手写字体字号 | 版式由模板保证；模型改不动样式，也就不会改坏 |
| **占位符替换** | 模板里写 `{{title}}` / `{{owner}}` / `{{date}}`，脚本全局替换 | 简单可靠；只适合封面与固定字段 |
| 从零设置 | 手动设字体、行距、页边距 | **禁止**。中文字体名、东亚字体属性、行距单位（twips）都是易错点，模型写不对且看不出来 |

模板清单与选择规则写进技能正文（什么需求用哪个模板），而不是让模型自由发挥。

### 3.5 校验三段，最后一段才是「看版面」

按成本从低到高，前一段不过就不做后一段：

| 段 | 做什么 | 判定 |
|---|---|---|
| 1. 重开 | `Document(output_path)` 打开，统计标题层级、段落数、表格数、字数 | 打不开 = 交付失败，**不许声称完成** |
| 2. 结构自检 | 章节数与骨架一致？每章有正文？表格有表头？ | 缺章节要明确说「第 X 章未写」 |
| 3. 渲染核版面 | `render.py` 转 PNG，**只取关键页**（封面 / 含表格的页 / 最长的页） | 模型真的看见图，才能说 `visually_reviewed=true` |

第三段有现成机制，不需要新建：工具在同一轮产出的图片会被回灌给视觉模型
（`services/agents/runtime/agent_runtime.py:1249` 的 `_attach_workspace_images`），
限制是**每次工具调用最多 4 张**、单张 4 MB、最长边缩到 1568
（`workspace_image_max_count` / `_max_bytes` / `_max_edge`，`config.py:657–661`）。

因此：

- 一份 12 页的文档**不可能**在一轮里逐页核完，技能正文必须写「只渲染关键页，最多 4 张」；
- 回灌成功会记 `workspace.image.attached` 事件，模型吃不了图会记
  `workspace.image.skipped(reason=vision_unavailable)`（`agent_runtime.py:1278`）。
  **`visually_reviewed` 的取值应当由这两类事件决定，而不是由模型自述**——这是把「诚实性」
  从措辞变成事实的关键一步；
- 没有视觉模型 / 没装渲染器时，明确输出「未做目视检查」，并说明缺什么。

### 3.6 改稿：两条路要分开讲

| 输入 | 现在怎么处理 | 本方案 |
|---|---|---|
| 上一轮的**产物** | 消息带 `artifact_ids`（≤5），或工具参数 `docx_id` 挂载 | 保持。这是唯一能真正「在原件上改」的路径 |
| 用户**上传的附件** | 解析成文本（≤12000 字）注入上下文，原件丢弃 | P1：附件落成产物（`source=upload`），再走挂载。见 §5 |

P1 的落盘要注意敏感级：上传件是新数据，级别取「当前运行级别」与「租户默认」的较严者
（`chat_attachments.py:77` 已有这个口径），落成产物时必须沿用同一级别，否则
「解析文本受管控、原件却不受」会开一个洞。

### 3.7 交付内容

一次文档任务的交付不是「一个 docx」，是四样东西：

1. **docx 产物**（主交付物），文件名有含义，不带时间戳乱码；
2. **Markdown 预览**走现成接口 `GET /api/v1/artifacts/{id}/preview`
   （只支持 docx，见 [doc-preview.md](../execution/doc-preview.md)），用户不下载就能读；
3. **变更说明**（改稿场景）：改了哪几章、各改了什么，一句话一条；
4. **如实说明**：哪些章节是补写的、版面有没有核过、有没有章节没写完。

## 4. 交付契约（写进技能正文）

```jsonc
{
  "deliverable": "document",
  "spec": {
    "genre": "proposal",            // weekly | proposal | report | minutes | whitepaper | manual
    "template": "proposal",         // 模板 id；空 = 平台默认
    "sections": 6,                   // 骨架章节数
    "target_chars": 3000,
    "lang": "zh-CN"
  },
  "progress": { "sections_done": 6, "calls": 3 },   // 续写了几次、写到哪
  "checks": {
    "reopened": true,
    "sections_complete": true,
    "rendered_pages": 3,            // 实际渲染并回灌的页数（0 = 没渲染）
    "visually_reviewed": true
  },
  "artifacts": ["artifact_id"]
}
```

契约的作用不是给模型看，是给**验收**看：§6 的验收项逐条对得上这些字段。

## 5. 分阶段

| 阶段 | 内容 | 验收口径 |
|---|---|---|
| P0-1 | 拆出 `document-authoring` 技能（体裁清单 + 结构先行 + 续写协议 + 校验三段） | 同一句「写一份 3000 字方案」跑 3 次：章节结构一致、字数落在 ±20%、每次都重新打开校验 |
| P0-2 | 镜内模板目录 + 三套默认模板（proposal / weekly / minutes） | 用模板出的文档，标题层级与页眉页脚与模板一致；不用模板时技能正文明确说「无母版」 |
| P0-3 | `visually_reviewed` 由事件判定，不由模型自述 | 关掉视觉模型时该字段必须是 `false`；开时必须有 `workspace.image.attached` 事件与之对应 |
| P1-1 | 上传附件落产物（`source=upload`）+ 走 `docx_id` 挂载 | 上传一份 5 页 Word 说「改第 3 段」，产出件保留原版式，且只有第 3 段变化 |
| P1-2 | 变更说明（章节级 diff） | 改稿交付附带「第 2 章：删了 2 句；第 3 章：新增表格」这样的清单 |
| P2 | 目录 / 页码 / 交叉引用等排版细节 | 生成的 docx 在 Word 里更新域后页码正确 |

**为什么 P1-1 不是 P0**：上传件落产物牵动敏感级、配额、清理策略，是独立的一块。
P0 先把「从零写一份好文档」做对，比先做「改用户的文件」收益更高、风险更低。

## 6. 边界（不做什么）

- **不做在线编辑器**。不提供「在浏览器里改 docx 再存回」。
  `doc-preview` 的 Markdown 往返刻意丢弃颜色/字体/图片（[doc-preview.md](../execution/doc-preview.md) §4），
  在它之上做编辑等于承诺「改完版式不变」，做不到。
- **不做文档比对工具的替代品**。变更说明是章节级的、给人看的一句话摘要，
  不是逐字符 diff，也不生成「修订模式」的 docx。
- **不接管 Word 的排版能力**。不做目录自动生成、不做样式主题、不做多栏/分节/文本框。
  需要这些的文档，正确做法是**给一份带这些的模板**，而不是让模型写 OOXML。
- **不保证「一次成型」**。技能正文明确：章节多就分批写，宁可多一次调用，不要压内容。
- **不处理扫描件 OCR 后的重排**。扫描版 PDF 走知识库 OCR（[knowledge-base.md](../knowledge/knowledge-base.md)），
  产物是文本，不是可编辑文档；要成稿只能重新生成。
- **不把正文塞进聊天**。超过 200 字的正文一律进文件，回复里只给摘要 + 下载链接。
  这条同时省 token 和保护阅读体验。

## 7. 验收

1. **可打开**：交付的 docx 能被 `Document()` 重新打开，`reopened=true`。
2. **结构齐**：`sections_done == sections`，缺章必须显式说明。
3. **版式可控**：用模板时，标题样式名与模板一致（脚本断言 `paragraph.style.name`）；
   不用模板时，交付说明里写明「无母版」。
4. **诚实**：`visually_reviewed` 与实际事件一致；渲染器缺失时值为 `false` 且有一句人话。
5. **改稿不越界**：P1 之后，改第 3 章不能改动第 1–2 章的文字（按段落文本比对断言）。
6. **成本可见**：一次 3000 字文档的调用轮次、token、耗时能从运行记录里读出来。

## 8. 测试计划

| 层 | 测什么 |
|---|---|
| 单元（无容器） | 模板占位符替换；样式名断言；章节统计函数；契约字段校验 |
| 技能文本 | 技能正文必须包含：续写协议四条、模板清单、校验三段、「不把正文塞进聊天」；路径常量与镜像 `COPY` 目标一致（沿用 `backend/tests/skills/test_builtin_skills.py` 已有的路径一致性断言） |
| 集成（有容器） | 两轮续写：第 1 轮产物 → 第 2 轮挂载追加 → 章节数 = 两轮之和，第 1 轮文字未被改动；渲染 4 页时回灌 4 张、渲染 6 页时只回灌 4 张 |
| 降级 | 关掉视觉模型 → `workspace.image.skipped` 事件存在、`visually_reviewed=false`；不装 LibreOffice → 渲染脚本 `--check` 报缺什么，交付说明写明未目视核对 |

## 9. 实现状态（P0）

| 交付物 | 位置 | 状态 |
|---|---|---|
| 技能正文 | `backend/app/builtin_skills/document-authoring/SKILL.md` | ✅ 含续写协议、模板清单、校验三段、诚实性条款 |
| 模板 | `docker/executor-office/templates/build_templates.py` 生成 `report/proposal/weekly/minutes.docx` | ✅ 构建时生成（仓库不存二进制） |
| 专家包 | `experts.json` 的 `document-writer` | ✅ 自动绑 `document-authoring` + `office-documents` |
| 测试 | `tests/skills/test_office_templates.py`（样式/占位符/页脚域/四路径一致）、`tests/skills/test_builtin_skills.py`（门控与正文契约） | ✅ |

**P1 补齐**：

- 上传附件落产物：`persist_message_attachments` 在写入附件原件的同时登记一条 `tool_artifacts`
  记录（`tool_name=upload`，`sha256` 与附件内容一致），可通过 `docx_id` / `pptx_id` 等只读挂载；
- 章节级变更说明：`app/services/artifacts/document_diff.py` 的 `section_diff(old_docx, new_docx)`
  按标题切章节，输出新增/删除段落与表格计数；
- `visually_reviewed` 事件判定：`GET /api/v1/runs/{run_id}/delivery-facts` 从
  `workspace.image.attached` / `workspace.image.skipped` 事件计算，不从模型自述读取。
- 技能包自定义模板：`office.exec` 的 `docx_template` 参数接受 `skill_name:templates/xxx.docx`，
  只允许当前 Agent 已绑定的技能包；挂载到 `input/document-template.docx`。

测试：`tests/conversations/test_chat_attachments.py`（上传件登记产物）、
`tests/storage/test_document_diff.py`、`tests/execution/test_delivery_facts.py`。
