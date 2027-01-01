# 画图与做视频任务

<!-- acceptance: video-playability status: implemented_pending_env -->
验收状态：**视频可播放性未验证**（[验收证据](../../acceptance/evidence/video-playability.md)）

<!-- acceptance: graphviz-schematic status: planned -->
验收状态：**Graphviz 示意图未实现**（[验收证据](../../acceptance/evidence/graphviz-schematic.md)）

> 对标对象：Octop 的 `media_generation` 判定；通用 Agent 产品的「图表 / 示意图 / 短视频」能力
> 状态：**图表与示意图已实现**（规格脚本 + `CHARTS` 构建参数 + 专家包；示意图走 Graphviz DOT）；生成式图与视频仍为设计稿
> 目标版本：V1.3 P1（图表）/ V1.4 P2（生成式图 / 视频）
> 关联：[enterprise-tasks.md](enterprise-tasks.md)、[storage-backends.md](../operations/storage-backends.md)、
> [binary-guard.md](../execution/binary-guard.md)、[cost-accounting.md](../operations/cost-accounting.md)

## 1. 问题

「画图做视频」在需求侧是一句话，在实现侧是**四类完全不同的东西**，混在一起做必然出错：

| 需求 | 例子 | 能力在哪 |
|---|---|---|
| A. 数据图表 | 季度营收柱状图、留存曲线 | 执行器内离线生成 |
| B. 示意图 | 架构图、流程图、组织图 | 执行器内离线生成（Graphviz） |
| C. 视觉素材 | 封面插画、风格化配图、产品效果图 | **必须外部生成模型** |
| D. 视频 | 幻灯片成片、图集配乐、生成式短视频 | 合成可在本地；生成必须外部 |

现状是四类都没有正规入口，且有四个具体障碍：

1. **执行器里没有任何绘图库**。镜像只有 `python-docx` / `openpyxl` / `python-pptx`
   （`docker/executor-office/Dockerfile:35`），没有 matplotlib、没有 Graphviz。
   模型想画图只能手写 SVG 字符串——能用，但中文字体、坐标轴、图例全靠手搓。
2. **执行器默认禁网**（`EXECUTOR_NETWORK_MODE=none`，`backend/app/core/config.py:627`）。
   这条是安全模型的地基，**不能为了「调图像 API」把网络打开**；一旦打开，
   `office.exec` 这条「模型给命令、容器里跑」的通道就成了任意出网通道。
3. **产物有硬上限**。单产物 5 MB、单次 20 份、总计 20 MB（`config.py:613`）。
   一段 10 秒 720p 视频约 2–5 MB，30 秒就超；把上限整体调大又会影响所有租户与磁盘。
4. **平台不会「渲染」视频**。下载接口是 `application/octet-stream` + attachment
   （`api/v1/tools/artifacts.py:237`），对话里也没有视频播放器
   （`services/tooling/builtin/delivery.py:11` 明确写了「原生媒体块是后续项」）。
   用户拿到的是一个「下载视频.mp4」链接，不是能拖进度条的播放器。

## 2. 根因

### 2.1 四类需求的信任边界不同，位置就不能相同

- A/B 只要**数据和库**，完全可以在禁网容器里算出来 → 放执行器，可离线、可审计、不计张数费用。
- C/D 需要**外部模型**（密钥、计费、条款、内容审核）→ 必须放在**有治理的后端工具**里，
  和 `web_search` 同构：没配 provider 就不注册、密钥只来自环境变量、
  出网过 `data_egress` 白名单、每次调用计成本。

**把 C/D 塞进执行器的唯一办法是给容器开网**，这等于用「画图」换掉整条执行链的安全模型。
不值得，也不该在 P0 讨论。

### 2.2 视频不是「一个大产物」，是「一条流水线」

一段 10 秒视频的生成包含：素材（图/PPT）→ 帧序列 → 编码 → 封面帧 → 元数据。
把它当「一次工具调用产出一个文件」，会同时踩中三个限制：调用超时（30 秒默认）、
产物上限（5 MB）、同步阻塞（生成式视频常常 30 秒到几分钟）。

所以视频的正确形态是**异步任务**：提交 → 轮询/回调 → 成品登记为产物。
平台已有这类基础设施（运行事件流、cron、工作流挂起），不需要新建队列。

## 3. 方案

### 3.1 能力分层（先定这张表，再谈实现）

| 能力 | 入口 | 执行位置 | 网络 | 默认 | 状态 |
|---|---|---|---|---|---|
| 数据图表 | `office.exec` 调 `render_chart.py` | 执行器（Office 镜像 + `CHARTS=on`） | 禁 | 随镜像 | ✅ 已实现 |
| 示意图 | 待定（Graphviz） | 执行器 | 禁 | — | 📋 未做 |
| 生成式图片 | `media.generate_image` | 后端进程 → provider | 白名单 | 关 | ✅ 已实现 |
| 幻灯片成片 | `video.slideshow` | 后端（ffmpeg） | 禁 | 关 | ✅ 已实现 |
| 生成式视频 | `media.generate_video` | 后端 → provider，异步 | 白名单 | 关 | ✅ 已实现 |
| 生成式音频 | `media.generate_audio` | 后端进程 → provider | 白名单 | 关 | ✅ 已实现 |

**为什么图表不是一条新工具**：`office.exec` 已经能跑容器里的 python，产物照样落
`/workspace/output/` 被收集、照样过策略/配额/审计。新增 `chart.render` 只会多出一片治理面，
而结构化并没有丢——输入仍是一份 JSON 规格，由**平台自己的脚本**校验（列宽、数值、图型），
模型无法借它执行任意代码。代价是模型要多写一次 heredoc，这个用技能正文里的模板抵消。

**命名约定**：平台确定的能力（图表）走 `office.exec` + 镜像脚本；外部模型能力统一叫 `media.*`，
有 provider 才注册——模型才不会被一个永远失败的工具拖住。

### 3.2 图表：数据必须来自文件，不能由模型手填（已实现）

入口是镜像里的规格脚本（`docker/executor-office/charts/render_chart.py`，
镜像内路径 `/opt/oaos/charts/render_chart.py`）：

```sh
python3 /opt/oaos/charts/render_chart.py --check   # 环境有没有 matplotlib / 中文字体
python3 /opt/oaos/charts/render_chart.py spec.json /workspace/output/chart.png
```

```jsonc
// spec.json
{
  "kind": "bar",                                  // bar | line | area | stacked_bar | pie | scatter
  "columns": ["月份", "营收", "成本"],              // 第一列是类别/时间轴
  "rows": [["1月", 120, 80], ["2月", 150, 96]],
  "series": ["营收", "成本"],                      // 可选，默认第一列以外全部
  "title": "2026 Q3 营收", "subtitle": "单位：万元",
  "theme": "corp",
  "size": {"width_in": 8, "height_in": 4.5},
  "output": {"dpi": 200}
}
```

三条硬规则：

1. **优先读产物里的数据**（xlsx / csv）。模型手填的数字无法核对，
   而图表恰恰是最容易被当真的东西——一张编出来的柱状图比一段编出来的文字危险得多。
2. **中文字体在脚本里设死**（Noto Sans CJK，取不到会显式警告），不靠模型记；
   `--check` 在缺字体时返回非零，交付前就能发现"中文会变方块"。
3. **规格先校验再渲染**：列数不一致、非数字、未知列、饼图多系列、行数 > 500 都在渲染前报错
   （退出码 2），不会画出一张"看起来对"的图。

出图之后进文档/幻灯片：PNG 是产物，`office.exec` 用 `png_id` 只读挂载到
`/workspace/input/chart.png`，再 `add_picture`。这条链路比"图表工具直接写进 pptx"更长，
但每一步都在既有产物/挂载契约里，没有新的状态。

### 3.3 示意图：Graphviz 而不是 Mermaid（未实现）

| 方案 | 体积 | 结论 |
|---|---|---|
| Graphviz（`dot`） | ~10 MB | ✅ 选它：DOT 语言简单、布局稳定、中文没问题 |
| Mermaid CLI | 需 Node + Chromium，~300 MB | ❌ 不做：为一个示意图拉一个浏览器 |
| 手写 SVG | 0 | ❌ 不做：布局不稳，产物不可维护 |

计划形态：仍走 `office.exec`，镜像里放一个 `render_diagram.py`（DOT 源码进、PNG/SVG 出），
与图表是同一个模式——不新增工具面。**本次没做**：镜像里还没有 graphviz，
技能也不能承诺一个不存在的脚本，所以视觉专家的边界里明确写了"不做示意图"。

### 3.4 生成式图片：后端工具，形状抄 `web_search`

```jsonc
// media.generate_image
{
  "prompt": "极简风格的季度报告封面，蓝色渐变，留白多",
  "size": "1536x1024",            // 受 provider 支持的枚举约束
  "count": 1,                      // 1–4
  "style": "flat"                  // provider 可选参数，统一收敛成枚举
}
// → {"artifact_ids": ["…"], "provider": "…", "cost_usd": 0.04, "hint": "…"}
```

必须复制的四条既有做法（见 [web-search.md](../tools/web-search.md) §4–5）：

1. **没配 provider 就不注册**，不注册就不出现在工具列表里（不给模型失败的机会）；
2. **密钥只来自环境变量**，不进工具参数、不落库、不出现在错误信息里；
3. **出网前过 `data_egress.check_destination("media", host)`**，租户白名单没授权就 403；
4. **结果不进上下文**：图片字节落 StorageBackend → 登记 `ToolArtifact` → 只回灌
   **缩略图**（受 4 张 / 4 MB / 1568px 的既有预算约束，`config.py:657`）+ `artifact_id`。

成本要落到既有计费口径（[cost-accounting.md](../operations/cost-accounting.md)）：
provider 返回的金额与张数记进运行成本快照，别让「生成了 40 张封面」这件事在账单上消失。

### 3.5 视频：先做「无剪辑的成片」，再谈生成

**路线 A：幻灯片 / 图集 → MP4（P2 第一步）**

```jsonc
// video.slideshow
{
  "sources": ["artifact_pptx_id"],   // pptx 或图片产物列表
  "seconds_per_slide": 5,
  "resolution": "1280x720",
  "cover": true,                      // 额外产出封面帧 PNG
  "subtitles": null                   // 可选：SRT 文本
}
// → {"artifact_id": "...", "duration_seconds": 50, "cover_artifact_id": "..."}
```

实现路径：LibreOffice 已经把 pptx 转成 PDF（渲染脚本就在做这件事），
`pdftoppm` 出帧序列，`ffmpeg -framerate 1/5 -i frame-%03d.png` 合成。
**全部离线**，不碰网络，不需要任何生成模型。这是「做个视频」最实用的 80%：
汇报成片、图集轮播、产品介绍。

**路线 B：生成式视频（P2 之后）**

形态与 `media.generate_image` 相同，但必须**异步**：

```text
POST 提交 → 立即返回 job_id（不占工具调用）
     ↓ 平台后台轮询 provider
完成 → 下载 → StorageBackend → 登记产物 → 事件通知
```

工具只负责「提交 + 查状态」，不能让一次工具调用阻塞三分钟：
`EXECUTOR_TIMEOUT_SECONDS` 与模型调用超时都不允许这么长，而且用户界面会以为卡死。

**路线 C：剪辑（不做）**。见 §6。

### 3.6 大产物通道：视频不能走执行器收集

这是本任务唯一的**结构性改动**，必须单独说清楚。

现状：执行器把 `/workspace/output/` 下的文件收集成产物，单文件上限 5 MB
（`EXECUTOR_MAX_ARTIFACT_BYTES`，`config.py:613`）。视频必然突破。

三个选项，选第三个：

| 选项 | 做法 | 问题 |
|---|---|---|
| 调大全局上限 | 改 `EXECUTOR_MAX_ARTIFACT_BYTES` | 影响所有工具与租户；容器内存 512 MB、磁盘配额也跟着变；已有部署被迫接受 |
| 按工具覆盖上限 | 给 `ToolDefinition.config` 加 `max_artifact_bytes` | 可行，但要改执行器协议（Rust 侧）与校验链，改动面比收益大 |
| **大产物不经执行器** | 视频由**后端**直接写 StorageBackend 并登记产物 | 不碰执行器；与生成式图片同一条路径（§3.4）；执行器仍守住 5 MB |

选第三个的代价是：**路线 A 的合成必须在后端做，或者执行器只出帧、后端编码**。
两个子方案：

- A1（更简单）：`video.slideshow` 在后端进程执行，调用系统 `ffmpeg`。
  需要后端镜像里有 ffmpeg（部署依赖，进降级登记表）；不经沙箱，因为它只处理
  平台自己产出的帧图，不接受任意命令。
- A2（更严格）：执行器出帧（受 5 MB 约束，PNG 序列很快超），后端编码。
  中间文件要走产物搬运，链路更长。

**推荐 A1**，并在文档与降级看板里写明「后端需要 ffmpeg」。理由：A1 处理的是
平台内部数据（帧图 + 参数），风险等级低于「任意命令执行」，却省掉一整条搬运链路。

### 3.7 交付与预览

| 产物 | 现在 | 本方案 |
|---|---|---|
| PNG / SVG | 下载链接；图片可回灌给模型 | P1：对话内内联显示（`delivery.py` 已返回 `type: "image"`，缺前端媒体块） |
| MP4 | 下载链接 | P2：封面帧内联 + 下载；播放器与 Range 请求单独验证 |
| 视频可播放性 | 未验证 | 必须显式验证：`FileResponse` 是否响应 `Range` 取决于 Starlette 版本，**不能假设「浏览器能播」** |

**先给封面帧再给视频**：一张图能在对话里立刻看到，视频要下载。
所以 `video.slideshow` 默认 `cover=true`，交付时先展示封面。

## 4. 分阶段

| 阶段 | 内容 | 验收口径 |
|---|---|---|
| P1-1 | 镜像 charts 变体：`ARG CHARTS=on` → matplotlib + graphviz | 中文图表无方块；`chart.render` 出 1600×900 PNG；镜像体积增量 < 150 MB |
| P1-2 | 图表渲染脚本 + 技能（`chart-authoring`）+ 专家包 | ✅ 已实现：规格校验 → 渲染 → 产物 → `png_id` 挂载；示意图未做 |
| P2-1 | `media.generate_image` 后端工具（provider 注册表 + 出网白名单 + 成本记账） | 未配 provider 时工具不注册；配了以后密钥不出现在任何响应/日志/错误里 |
| P2-2 | `video.slideshow`（后端 ffmpeg）+ 封面帧 + 降级登记 | 5 页 pptx → 25 秒 MP4；封面可内联；ffmpeg 缺失时明确 422 而不是 500 |
| P2-3 | `media.generate_video` 异步任务（提交 / 轮询 / 落产物 / 通知） | 提交后工具立即返回 job_id；完成后产物可下载；失败有原因 |
| P3 | 前端媒体块（图片内联 / 视频播放器 + Range） | 对话里能直接看图；视频能拖进度 |

## 5. 边界（不做什么）

- **不做视频剪辑器**。没有时间轴、没有转场、没有轨道、没有字幕编辑器。
  「剪一下这段」的正确回答是「请用剪映 / Premiere」，而不是做一个更差的编辑器。
- **不给执行器开网络**。生成式能力一律在后端。这条不做例外——一旦为「画图」开网，
  同一张网也能用来传数据出去。
- **不自建图像 / 视频模型**。只做 provider 适配（与 [tool-expansion-plan.md](../tools/tool-expansion-plan.md)
  对 `media_generation` 的判定一致，本方案只改了「什么时候接入」）。
- **不做版权与肖像合规判定**。不承诺「生成内容可商用」；生成式产物默认带
  `source=generated` 标记与 provider 归属，是否可用由用户与其法务判断。
- **不做 TTS 配音**（P2 范围内）。`video.slideshow` 先做无声成片 + 可选 SRT；
  配音接入与生成式视频同属外部 provider，另立项。
- **不承诺 4K / 长视频**。720p、≤60 秒是能力边界，写在工具描述里。
- **不用手写 SVG 代替图表库**。手搓 SVG 无法保证坐标轴刻度、图例、中文排版。

## 6. 验收

1. **图表可核**：数据来源是产物文件时，图上数值与文件逐格一致（脚本断言）。
2. **中文正常**：渲染图中文字符无方块、无字体回退（人工抽检 + 像素级非空断言）。
3. **不出网**：执行器内两个渲染工具在 `network_mode=none` 下正常工作。
4. **有治理**：`media.*` 未配 provider 不注册；出网目的地在白名单外返回 403；
   密钥不出现在响应、日志、审计、错误信息里。
5. **大产物可用**：视频产物 > 5 MB 仍可登记与下载；执行器的 5 MB 上限未被改动（回归断言）。
6. **降级可见**：后端缺 ffmpeg / provider 未配，都能在降级登记表与工具缺失上体现出来。
7. **成本可见**：生成式图片与视频的金额出现在用量报表里，与 provider 账单能对上。

## 7. 测试计划

| 层 | 测什么 |
|---|---|
| 单元 | 图表配置 → matplotlib 调用的映射；DOT 模板渲染；provider 响应归一化（缺字段跳过）；成本记账字段 |
| 契约 | 未配 provider 时 `media.*` 不在工具表里；`chart.render` 在 `network_mode=none` 下可用；产物上限断言未被放宽 |
| 集成（有容器） | 从 xlsx 产物出图 → 数值一致；pptx → PNG 帧 → MP4 时长与页数匹配；封面帧可下载 |
| 集成（后端） | ffmpeg 缺失 → 422 且提示装什么；视频 > 5 MB 正常登记 |
| 安全 | 出网白名单外 403；密钥不进错误信息；生成式产物的 `source` 标记正确；L3/L4 敏感级下产物下载仍走既有管控（`api/v1/tools/artifacts.py:230`） |

## 8. 实现状态（图表）

| 交付物 | 位置 | 状态 |
|---|---|---|
| 渲染脚本 | `docker/executor-office/charts/render_chart.py`（`--check` / 规格校验 / PNG·SVG） | ✅ |
| 镜像接线 | `Dockerfile`：`ARG CHARTS=off`，`--build-arg CHARTS=on` 时装 matplotlib；脚本总是 COPY | ✅ |
| 路径契约 | `backend/app/services/tooling/office/shared/charts.py`（脚本 / spec / 输出三个常量） | ✅ |
| 输入挂载 | `office.exec` 增加 `png_id` → `/workspace/input/chart.png` | ✅ |
| 技能 | `backend/app/builtin_skills/chart-authoring/SKILL.md` | ✅ |
| 专家包 | `experts.json` 的 `visual-designer` + 中英模板 | ✅（图表 + 示意图） |
| 测试 | `backend/tests/skills/test_office_charts.py`：规格校验 12 条、`--check` 三条降级路径、BOM、路径三处一致、Graphviz 路径与缺依赖提示 | ✅（真正的渲染在无 matplotlib 的机器上 skip） |

**已补**：示意图（Graphviz DOT → PNG/SVG，`render_diagram.py`，随 `CHARTS=on` 安装 graphviz）；
`media.generate_image`（OpenAI 兼容 `/images/generations`，只接受 `b64_json`，未配置 provider 时不注册，
生成结果直接登记为 `tool_artifacts`，密钥不进入错误信息）；对话交付卡片对 `image` / `video` 类型
通过鉴权 blob 内联显示图片与 `<video controls>` 播放器；`video.slideshow`（后端 ffmpeg 把多张图片产物或一份 pptx 产物
合成无声 MP4，返回视频与首图封面 artifact_id；pptx 先用 LibreOffice 转 PDF、PyMuPDF 逐页渲染，
缺 ffmpeg / LibreOffice 时明确 422）。

**已补**：`media.generate_video`（异步任务：`media.generate_video` 提交返回 `job_id`，
`media.video_status` / `GET /api/v1/media/jobs/{job_id}` 轮询；provider 走 OpenAI 兼容的
`POST/GET /videos/generations`，只接受 `b64_json`；后台 worker 轮询并在完成后把视频登记为产物；
provider 返回 `duration` 时按真实时长结算任务预算）。
需要配置 `MEDIA_VIDEO_BASE_URL` / `MEDIA_VIDEO_API_KEY` / `MEDIA_VIDEO_MODEL`。

**已补**：`media.generate_audio`（OpenAI 兼容 `POST /audio/speech`，支持 mp3/wav/opus/aac/flac，
生成结果登记为产物；未配置 `MEDIA_AUDIO_BASE_URL` / `MEDIA_AUDIO_API_KEY` / `MEDIA_AUDIO_MODEL`
时不注册）。

**未做**：无（生成式图片/视频/音频链路已具备；实际 provider 需按上述接口适配）。

体积账：`CHARTS=on` 会多装 matplotlib（约 +120 MB）。默认关，因为它只服务图表这一类任务；
不开时 `--check` 会明确说"镜像没开图表能力"，技能要求此时退回原生图表而不是手写 matplotlib。
