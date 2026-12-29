# 企业任务总纲（PPT / 文档 / 图与视频 / 市场调研）

> 对标对象：Octop 的成品技能 + 专家库；通用办公 Agent 产品的「任务 → 交付物」形态
> 状态：**P0–P3 已实现**（前端「任务」视图 + 模板 API + 会话级任务预算）
> 目标版本：V1.3 起分批交付（P0 随本次改动落地，见 §9）
> 关联：[office-documents-skill.md](../tools/office-documents-skill.md)（现有的 Office 执行能力）、
> [artifact-center.md](../execution/artifact-center.md)、[doc-preview.md](../execution/doc-preview.md)、
> [web-search.md](../tools/web-search.md)、[skill-packages.md](../tools/skill-packages.md)、
> [workflow-dsl.md](../workflows/workflow-dsl.md)
> 子文档：[document-authoring.md](document-authoring.md)、[deck-authoring.md](deck-authoring.md)、
> [visual-and-video.md](visual-and-video.md)、[market-research.md](market-research.md)

## 1. 问题

平台现在能「对话」，但企业要的是**交付物**：一份能发出去的 Word、一份能上会的 PPT、
一张能贴进汇报的图、一段能发群的视频、一份能被质疑时逐条回源的调研报告。

现状最接近这件事的是 [内置 Office 文档技能](../tools/office-documents-skill.md)：
模型调 `office.exec` 在隔离执行器里跑 python-docx / python-pptx，成品落进
`/workspace/output/` 变成产物，用户下载。这条路是通的，但把它当「企业任务」交付会撞上五类问题：

1. **只有通道，没有规格**。`office.exec` 只承诺「容器里能跑命令」，不承诺产物长什么样。
   于是同一句需求，换一个模型就是三种版式；没有任何地方记录「这次交付应当满足什么」。
2. **没有素材与模板**。企业文档不是白纸起步：有模板、有母版、有字号规范、有上一版。
   现在模型只能从 `Document()` 空文档开始画。
3. **没有校验闭环**。技能正文已经强调「不要声称自己做过目视检查」，确实可以把 PNG 渲染出来，
   但渲染出来的图回灌给模型这条路没有入口——模型只能「猜」版面对不对。
4. **交付通道有硬上限**。单产物 5 MB、单次最多 20 个、总计 20 MB
   （`backend/app/core/config.py:613`），一份带图的 PPT 很容易顶到；视频根本放不下。
5. **过程不可复核**。调研结论、数据、引用都在模型的自然语言里，没有「这条结论来自哪个 URL、
   什么时候抓的、原文怎么写的」这层结构化记录。

## 2. 根因

把五个问题归到一起，根因只有两条。

### 2.1 平台的能力单元是「会话」，不是「任务」

一个会话有 Agent、有历史、有工具，但**没有交付物规格**。而企业任务的本质是：
**先有一个可验收的交付物定义，再倒推要什么素材、什么步骤、什么检查**。

会话模型下，「做一份 PPT」和「今天天气怎么样」在平台眼里是同一类事情——都是发一条消息。
差别全压在模型的 system prompt 里，落不到可治理的对象上。这就是为什么：

- 无法在任务开始前声明「8 页、16:9、用公司母版、每页不超过 40 字」；
- 无法在交付前自动跑一遍检查（而不是指望模型自觉）；
- 无法按任务核算成本（搜索了多少次、生成了多少张图）。

### 2.2 三条硬约束决定了任务必须「落文件、再校验」

这三点不是设计选择，是当前实现的既成事实，任何任务设计都必须绕着它们走：

| 约束 | 事实 | 对任务设计的影响 |
|---|---|---|
| 模型单次输出上限 | `MODEL_MAX_OUTPUT_TOKENS` 默认 2048（`backend/app/core/config.py:362`） | 长文档**不可能**靠一次回复说完；必须写成文件、分段生成 |
| 上下文预算 | `CONTEXT_MAX_CHARS` 默认 64000（`config.py:134`），工具轮次上限 24（`config.py:149`） | 「检索 50 个网页再写报告」必须先沉淀成结构化清单（证据表），不能全塞上下文 |
| 执行器 | 默认 `EXECUTOR_NETWORK_MODE=none`（`config.py:627`），单产物 5 MB | 需要联网的生成（图像/视频模型）**不能**放在执行器里做；大产物需要另一条通道 |

于是四个任务共享同一条流水线，而不是四套系统：

```text
取材（检索 / 上传 / 模板） → 起草（写文件，不是写回复） → 校验（重开 / 渲染 / 回源） → 交付（产物 + 说明） → 复用（模板 / 案例）
```

## 3. 方案

### 3.1 先定义「企业任务」是什么

一个企业任务 = **六件东西**，缺一件就会退化成一次闲聊：

| 要素 | 承载物 | 现状 |
|---|---|---|
| 交付物规格 | 技能正文里的「交付契约」段落 + 任务输入参数 | ⚠️ 无统一位置，散落在 prompt |
| 素材 | 上传附件 / 产物输入挂载 / 知识库 / 检索结果 | ✅ 都有通道，但互相不衔接 |
| 技能 | `skills` 表（正文注入 system prompt） | ✅ 有，但只有一条通用 `office-documents` |
| 执行环境 | 执行器镜像（`config.image`，目前只有 office 镜像） | ⚠️ 缺图表/视频渲染依赖 |
| 校验 | 重新打开 / 渲染 PNG / 来源回访 | ⚠️ 有渲染脚本，无回灌入口 |
| 交付 | 产物 + `send_file_to_user` 的 `download_url` | ✅ 已实现 |

**结论：底座基本齐了，缺的是「规格、模板、校验回灌、登记」四样薄东西。**
所以本方案**不新建任务子系统、不加任务表、不加新端点族**，只在既有三个面上加薄层：
技能（规格与模板）、执行器镜像（能力）、产物（校验与登记）。

### 3.2 四个任务的定位不同，实现路径也不同

这是本总纲最重要的判断。把四个任务当成同一类东西做，一定会做出一个什么都做不好的东西。

| 任务 | 本质 | 生成在哪里 | 主要依赖 | 优先级 |
|---|---|---|---|---|
| [写文档](document-authoring.md) | 生成类，**本地可闭环** | 执行器 | python-docx + 模板 + 渲染校验 | **P0** |
| [做 PPT](deck-authoring.md) | 生成类，**版面极敏感** | 执行器 | python-pptx 母版/版式 + 逐页渲染 | **P0** |
| [画图与做视频](visual-and-video.md) | 图表可本地；插画/视频**必须外部模型** | 图表→执行器；生成→后端工具 | matplotlib/graphviz；视频编解码 ffmpeg | P1（图表）/ P2（视频） |
| [市场调研](market-research.md) | 检索类，**可核验性是全部价值** | 后端 + 执行器 | web_search/web_fetch + 证据表 + 工作流 | P1 |

三条路线差异写清楚，避免后面反复争论：

- **本地生成（文档 / PPT / 图表）**：能力放进执行器镜像，产物走既有产物中心。
  优点是可离线、可审计、不按张计费；缺点是镜像体积（Office 已 600 MB 量级）。
- **外部模型生成（插画 / 生成式视频）**：能力放在**后端进程**，做成一个受治理的工具
  （和 `web_search` 同构：没配 provider 就不注册、密钥只来自环境变量、出网过
  `data_egress` 白名单、按调用计成本）。**不能**放进执行器：执行器默认禁网，
  为它开白名单等于给任意命令一个出口。
- **检索（调研）**：能力已经存在，缺的是**编排与登记**——把「查了什么、抓到什么、什么时候抓的」
  沉淀成结构化产物，报告只是它的渲染结果。

### 3.3 共用底座：现状与缺口

| 底座 | 现状（文件位置） | 缺口 | 本方案的处理 |
|---|---|---|---|
| 技能注入 | `skills` 表 + 内置播种（`services/skills_catalog/builtin_skills.py:131`） | 内置技能一律默认停用、按配置门控；只有一个通用技能 | 按任务拆技能：每个任务一份方法论 + 一份交付契约；沿用播种与门控 |
| 模板资产 | 技能包资源落盘 `Skill.package_dir`（[skill-packages.md](../tools/skill-packages.md)） | **内置技能刻意不带宽资源**（资源在镜像里）；模板没有进容器通道 | 模板跟随镜像（首选）或跟随技能包（自定义），两条路都写进子文档 |
| 执行环境 | `EXECUTOR_OFFICE_IMAGE` 门控的 office 镜像（`config.py:601`） | 图表能力要 `--build-arg CHARTS=on`；无 graphviz / ffmpeg | 扩镜像，不新增镜像种类（见 §3.5） |
| 产物 | `ToolArtifact`（`models/entities.py:1265`）+ 下载 + docx 预览 | 5 MB / 20 份上限；视频无预览；无「交付规格」记录 | 小产物走现状；大产物单独立项（§5）；预览按扩展名加转换器 |
| 检索 | `web_search`（tavily/serper/bocha，`services/tooling/builtin/web.py:187`）、`web_fetch`、`knowledge_search` | 无来源登记、无抓取时间、无站点限定、无并发 | 证据表产物 + 工作流并发（market-research 子文档） |
| 编排 | 工作流 DSL（11 类节点）+ 子代理 + cron | 缺任务级模板 | 用工作流定义「调研流水线」，不新增引擎 |
| 治理 | 策略 / 审批 / 配额 / 敏感级 / 审计 | 已补**任务级预算**（按会话限制搜索次数、出图张数、视频时长） | 从任务模板创建会话时建立 `TaskBudget`，工具网关按调用扣减 |

### 3.4 文档与 PPT 的交付契约（统一样式）

两个生成类任务共用一个契约形状，写进各自技能正文，模型必须逐条自检，缺一项就要在回复里说明：

```jsonc
{
  "deliverable": "deck",            // document | deck | chart | video | report
  "spec": {
    "page_count": 8,                // 页数 / 章节数
    "aspect": "16:9",               // 版面
    "template": "corp-q3",          // 母版/模板 id（空 = 平台默认）
    "lang": "zh-CN"
  },
  "checks": {
    "reopened": true,               // 用 python-docx / python-pptx 重新打开通过
    "rendered": true,               // LibreOffice → PNG 渲染成功
    "visually_reviewed": false,     // 视觉模型逐页核过（false 必须如实说）
    "sources_cited": 0              // 引用了多少条来源（调研类必填）
  },
  "artifacts": ["artifact_id_1"]
}
```

`visually_reviewed` 这个字段是刻意的：现状是「能不能看得见版面」取决于运维有没有装渲染器，
模型很容易在看不见的时候**声称看过**。技能正文已有诚实性要求
（`backend/app/builtin_skills/office-documents/SKILL.md:28`），这里把要求变成结构化字段，
让「没核过」可见、可统计，而不是只靠措辞。

### 3.5 镜像策略：一个镜像，按需变体

不新增镜像族，只在 `docker/executor-office/Dockerfile`（现在 43 行）上做**可选的构建参数**：

```dockerfile
# 现状（43 行）：libreoffice-writer/calc/impress + poppler + （CJK 字体）+ 3 个 python 包
# 拟增（P1）：charts 变体 → matplotlib（出 PNG/SVG 图表）+ graphviz（示意图）
# 不放进镜像：ffmpeg。视频合成在后端进程做（见 visual-and-video.md §3.6），
#   理由是产物 5 MB 上限 + 执行器禁网，两者都不适合在容器里编长视频。
```

理由：镜像已经装了 LibreOffice（600 MB 量级），matplotlib 与 graphviz 是**同一个量级里的小增量**；
再开一个新镜像意味着运维要维护两套 `EXECUTOR_*` 配置、两套排障路径，收益不抵成本。

**构建体积要显式承认**：不开这些能力的部署方不该被迫下载 700 MB 镜像。
所以用 `ARG` 控制、默认不装，并在文档里写清「开了才多大」。

### 3.6 需要新增的只有三件「薄东西」

| # | 薄东西 | 形态 | 为什么必须新增 |
|---|---|---|---|
| 1 | **模板资产通道** | 执行器镜像内 `/opt/oaos/templates/<id>/`（内置）+ 技能包 `templates/` 目录（自定义） | 现状模型只能从空文档开始画，这是版式失控的根因。注意：技能包资源白名单里**没有 `.pptx`**（[skill-packages.md](../tools/skill-packages.md) §2 只有 `.docx` / `.xlsx`），自定义 PPT 模板要先把这一行补上 |
| 2 | **校验回灌** | 渲染出的页面 PNG 作为图文块回灌给视觉模型（复用工作区图片中间件） | 没有它，「目视检查」只能靠模型编 |
| 3 | **证据登记** | 一个 JSON 产物（`evidence.json`）+ 报告渲染器 | 调研报告的价值在可回源；自然语言引用无法核对 |

三件都是「既有机制的组合」，不引入新抽象：
模板走存储与挂载，回灌走 `workspace_image`，证据走产物。

**当前状态**（本次改动后）：

| 薄东西 | 状态 | 说明 |
|---|---|---|
| 模板通道 | ✅ 内置部分已实现 | `docker/executor-office/templates/build_templates.py` 在构建镜像时生成 4 套 docx + 1 套 pptx；自定义模板走技能包仍未做（资源白名单缺 `.pptx`） |
| 校验回灌 | ✅ 机制已有 + 技能已要求 | 回灌是既有能力（`agent_runtime.py:1249`）；本次把「一次最多 4 张、只看关键页、没收到图就说没核过」写进了技能正文 |
| 证据登记 | 🚧 口径已定，字段未补 | `market-research` 技能已定证据表 schema 与交叉验证规则；`web_fetch` 仍不返回 `fetched_at` / `content_sha256` |

### 3.7 Agent 与专家包：能力的分发形态（不是能力本身）

平台**现在就能加 agent**，而且不止一条路：

| 路径 | 机制 | 位置 |
|---|---|---|
| Agent 模板 | 296 个角色（含 3 个企业任务专家），一键创建 Agent（正文即 system prompt） | `backend/app/agent_templates/library/`、`POST /agent-templates/...` |
| 专家包 | `experts.json` 给模板挂 `welcome_message` / `quick_prompts` / `skills` / `subagents`，创建时自动绑技能、把子代理落成普通 Agent | `backend/app/agent_templates/library/experts.json`（见 [agent-templates.md](../agents/agent-templates.md) §「专家包机制」） |
| 一键装默认专家 | `default_expert` 名单一次装进租户，幂等补齐 | `POST /agent-templates/install-defaults` |
| 默认 Agent | 空租户按需建「智能体指挥家」 | `GET /agents?ensure_default=true` |

但一个 Agent 行能承载的字段只有：`system_prompt` / `model` / `skill_names` /
`default_knowledge_base_ids` / `secret_names` / MCP 开关 / 目录与守卫 / 语义缓存 /
欢迎语与快捷提示（`models/entities.py` `Agent`）。**它是「怎么想、怎么说、被允许用什么」，
不是「拿什么做」**。四个任务的差距逐条对一下：

| 想要的效果 | 加 agent 能解决吗 | 实际要靠 |
|---|---|---|
| 知道周报该分几段、方案该写哪些章 | ✅ 能（system_prompt + 体裁技能） | `document-authoring` 技能 |
| 真的产出一个 `.docx` | ❌ 不能 | `office.exec` 注册 + Office 镜像 |
| 有公司母版、标题层级一致 | ❌ 不能 | 模板资产（§3.6 第 1 项） |
| 说「我看过版面了」且是真的 | ❌ 不能 | 渲染 + 图片回灌 + 事件判定（§3.6 第 2 项） |
| 报告里每条结论能点回 URL | ❌ 不能 | 证据对象 + `web_fetch` 带抓取时间（§3.6 第 3 项） |
| 交付一段 30 秒视频 | ❌ 不能 | ffmpeg + 大产物通道（[visual-and-video.md](visual-and-video.md) §3.6） |

所以结论是：**agent 是能力的分发形态**。加 agent 便宜、立刻可做，而且必须做——
否则用户面对的是「一堆技能和开关」；但只加 agent 而不补那三件薄东西，
agent 会变成一个会说「我来做 PPT」然后反复撞空工具的空壳。

四个专家包与本方案同批交付（P0 就做，不需要改代码，只是在 `experts.json` 里加条目）：

| 专家包 | 绑定技能 | 建议放行的工具 | 状态 |
|---|---|---|---|
| 文档专家 `document-writer` | `document-authoring` + `office-documents` | `office.exec`、`send_file_to_user`、`artifact.read` | ✅ 已交付 |
| 演示专家 `deck-builder` | `deck-authoring` + `office-documents` | 同上 | ✅ 已交付 |
| 调研专家 `market-analyst` | `market-research` + `document-authoring` + `office-documents`；子代理：检索员 / 事实核查员 | `web_search`、`web_fetch`、`knowledge_search`、`office.exec`、`send_file_to_user` | ✅ 已交付 |
| 视觉专家 `visual-designer` | `chart-authoring` + `office-documents` | `office.exec`、`send_file_to_user` | ✅ 已交付（只有图表；示意图未做，边界里写明） |

三条硬约束，写在专家包里要能避免「装了却用不了」：

1. **技能必须已存在**才绑得上；不存在时现有实现是**跳过绑定并记日志**，不报错
   （[agent-templates.md](../agents/agent-templates.md) §「捆绑技能怎么落地」）。
   所以专家包的 `skills` 清单必须与内置技能名逐字一致，并在测试里断言。
2. **工具策略是 deny-by-default**：`office.exec`、`web_search`、`chart.render`
   都不会自动放行（`web_search` / `web_fetch` 例外，在 `DEFAULT_ALLOWED_TOOLS` 里）。
   专家包只能「建议」白名单，真正放行仍要租户管理员在工具策略里做。
3. **不放 Secret、不指定模型**：模型沿用租户默认（`MODEL_NAME` 或模型目录里的设置），
   密钥按租户配。专家包把凭据写死，等于在模板里藏了一个谁也找不到的依赖。

一个要明确写的反模式：**不要为了「省事」建一个全工具放行的万能 agent**。
那等于把治理关掉——审批、配额、敏感级全部失效，而这正是平台存在的理由。

## 4. 分阶段

| 阶段 | 内容 | 交付物 | 验收 |
|---|---|---|---|
| **P0** | 文档与 PPT 技能拆分 + 交付契约 + 默认模板 + 逐页渲染回灌 + 两个专家包（§3.7） | 2 份技能正文（`document-authoring` / `deck-authoring`）、镜内模板目录（`templates/docx`、`templates/pptx`）、`experts.json` 的 `document-writer` / `deck-builder` 条目 | 同一句需求跑 3 次，页数/字号/标题层级一致；`visually_reviewed` 与实际渲染器可用性一致；用专家包建出的 Agent 技能已绑、欢迎语与快捷提示正确 |
| **P1** | 图表（matplotlib，规格脚本）+ 调研流水线（证据表 + `web_fetch` 证据字段） | 镜像 `CHARTS` 参数、`chart-authoring` 技能、`research` 技能与证据字段、1 份工作流模板 | 图表可直接进 PPT；报告里每条结论可点回 URL 且有平台记录的抓取时间 |
| **P2** | 生成式图 / 视频 provider + 大产物通道 | `media.generate_image` / `media.generate_video`（后端）、`video.slideshow`（后端 ffmpeg）、产物直写 StorageBackend | 未配 provider 时工具不注册；视频产物不经执行器也能登记与下载；执行器的 5 MB 上限保持不变 |
| **P3** | 任务入口（前端「任务」视图）与任务级预算 | 前端「任务」页 + `GET /api/v1/task-templates`（四类模板）+ 会话级 `TaskBudget` | 用户不写 prompt 也能从模板发起一次任务；超出搜索/出图/视频预算时调用被拒绝 |

**为什么 P3 排最后**：任务入口是「怎么发起」，前两阶段解决「做出来的东西能不能用」。
先做入口等于把不可用的产物更快地送到用户手上。

## 5. 四个任务共同的边界（不做什么）

这一节比「要做什么」更能防止范围膨胀。逐条都是**明确不做**，不是「以后再说」：

- **不做 Office / Keynote 的替代品**。不实现富文本编辑、不做版式可视化编辑器、不做协同编辑。
  交付物是文件，编辑在 Word / PowerPoint 里做。
- **不做在线 Markdown ↔ docx 双向编辑**。`doc-preview` 的往返刻意丢弃颜色、字体、图片
  （见 [doc-preview.md](../execution/doc-preview.md) §4）；在这之上做编辑器，等于承诺
  「改完不影响版面」，而这是做不到的。
- **不自带图像 / 视频生成模型**。平台是 Agent 平台，不是模型平台；只做 provider 适配 + 治理。
  与 [tool-expansion-plan.md](../tools/tool-expansion-plan.md) 对 `media_generation` 的判定一致
  （原文：需要图像/视频供应商，暂不）。本方案改的是**触发条件**：等真的有 provider 与需求时，
  按 §3.2 的形态接入，而不是永远不做。
- **不做视频剪辑器**。不做时间轴、不做转场特效、不做字幕编辑。P2 的「视频」只包含
  「幻灯片 / 图集 → 固定时长 MP4（可选 SRT 字幕）」这一类**无剪辑**产物，且先做无声成片。
- **不绕过登录墙、付费墙、robots**。调研只取公开可访问页面；`web_fetch` 现在就不跟随 302、
  不执行 JS、不带 Cookie（[web-search.md](../tools/web-search.md) §5），这条不放松。
- **不承诺「像人做的」**。不写「AI 检测规避」「拟人化改写」。质量目标是**可核对**，
  不是**不可识别**。
- **不为四个任务各建一套 API**。全部复用 `skills` / `tool_artifacts` / `workflows`；
  新增端点只有大产物通道一处（P2），且必须先有 P0/P1 的真实产物撑不住 5 MB 的证据。

## 6. 怎么判断做成了

不看「能不能生成」，看这四条：

1. **打得开**：产物能被对应软件打开，重新打开校验通过（不是「生成成功」）。
2. **版面核过**：`visually_reviewed=true` 时必须有对应的 PNG 与视觉模型的实际判断记录；
   渲染器缺失时必须是 `false` + 一句人话。
3. **来源可点**：调研类交付里每一条外部事实都能点回 URL，并带**平台记录的**抓取时间
   （不是模型写的时间）。
4. **成本可见**：一次任务的搜索次数、生成张数、token 与金额能从既有用量报表里读出来
   （见 [usage-report.md](../operations/usage-report.md)）。

## 7. 风险与取舍

| 风险 | 表现 | 取舍 |
|---|---|---|
| 镜像膨胀 | 运维不愿为「可能用不到」的能力付 700 MB | 默认关，ARG 开启；文档写清体积 |
| 视觉校验成本 | 逐页回灌 PNG 会显著增加 token 与延迟 | 只回灌**关键页**（标题页 / 表格页 / 图表页），其余抽查 |
| 模板僵化 | 强制母版会让「创意型」需求被压扁 | 模板是默认值不是强制值；技能正文写明何时可以不用 |
| 调研幻觉 | 模型编 URL 与数字 | 证据表只接受 `web_fetch` 真实返回的内容；没抓到的结论标记 `unverified` |
| 大产物 | 视频天然超 5 MB | 单独立项，不在 P0/P1 里假装解决（见 visual-and-video §6） |

## 8. 写这四个任务文档的约定

沿用 [功能文档索引](../README.md) §「写新功能文档的约定」，另加两条本目录专属：

1. 每份子文档必须写清**「模型要遵守什么」与「平台保证什么」**——两者混在一起，实现时就会
   把平台该做的检查写成提示词，然后再也验不了。
2. 引用执行器行为时，写清是**镜像内能力**还是**平台契约**。前者可以随运维配置消失，
   后者不能；技能正文里必须能区分这两者，否则模型会在缺依赖时假装成功。

## 9. 实现状态（P0）

| 交付物 | 位置 | 状态 |
|---|---|---|
| 写文档技能 | `backend/app/builtin_skills/document-authoring/SKILL.md` | ✅ |
| 做 PPT 技能 | `backend/app/builtin_skills/deck-authoring/SKILL.md` | ✅ |
| 市场调研技能 | `backend/app/builtin_skills/market-research/SKILL.md` | ✅（证据表口径；`web_fetch` 已带证据字段） |
| 图表技能 | `backend/app/builtin_skills/chart-authoring/SKILL.md` + `docker/executor-office/charts/render_chart.py` | ✅（镜像需 `--build-arg CHARTS=on`；示意图未做） |
| 证据表渲染 | `docker/executor-office/evidence/render_evidence.py`（固定列名/状态/超链接） | ✅ |
| 版面核对信号 | `_attach_workspace_images` 把图片张数与「没送到」都告诉模型 | ✅（`visually_reviewed` 仍是模型声明，平台侧可查事实是事件与注入消息） |
| 模板身份（单一事实来源） | `backend/app/services/tooling/office/shared/templates.py` | ✅ |
| 模板生成器 | `docker/executor-office/templates/build_templates.py`（构建镜像时生成 4 套 docx + 1 套 pptx） | ✅ |
| 镜像接线 | `docker/executor-office/Dockerfile`（COPY + RUN，模板不进 git） | ✅ |
| 技能门控 | `BUILTIN_REQUIREMENTS`：四份任务技能都依赖 `EXECUTOR_OFFICE_IMAGE` | ✅ |
| 专家包 | `backend/app/agent_templates/library/experts.json`：`document-writer` / `deck-builder` / `market-analyst` / `visual-designer` | ✅ |
| 专家角色 | `library/{zh,en}/specialized/{document-writer,deck-builder,market-analyst,visual-designer}.md`（中英双份，297 个模板） | ✅ |
| 测试 | `tests/skills/test_office_templates.py`（生成器 + 四路径一致）、`tests/skills/test_builtin_skills.py`（门控与正文契约）、`tests/agents/test_expert_meta.py`（专家只绑真实技能） | ✅ |

**未做（按计划留给后续）**：`visually_reviewed` 的事件判定（现在是技能正文自律 + 既有回灌机制）、
上传附件落产物、变更说明 diff、charts 镜像变体、`media.*`、视频、前端媒体块。

模板是**生成**的不是提交的二进制：改版式就改 `build_templates.py`，PR 里能看见改了字号还是页边距。
