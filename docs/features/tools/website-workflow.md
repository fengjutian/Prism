# 网站复刻验收与工作流检查

在工具中心选择执行 Agent，按需放行下表工具，并给该 Agent 绑定项目目录。产物类工具需要编辑权限，文件通过产物中心下载。套用模板不会增加权限。

## 一次验收

1. 将参考页面和复刻页面分别放在授权目录的 reference/index.html 和 candidate/index.html，连同 CSS、字体、图片一起保存。动态页面先导出静态版本。
2. 在编排的新建工作流界面点「套用工作流模板」，选「网站复刻验收」和执行 Agent，检查定义后保存。给该 Agent 放行 site.assets、site.regression、site.report。
3. 运行时按下面的示例调整相对路径。通过 API 创建且未绑定 Agent 时还需传入 agent 字段，值为 Agent ID。

```json
{"reference":"reference/index.html","candidate":"candidate/index.html","max_ratio":0.01,"max_shift":4}
```

流程并行检查两份静态资源清单，再对比 390×844、768×1024、1440×900 三个视口。每个视口逐像素比较 RGB 通道，默认任一通道差值超过 12 即计为变化。变化比例超过 1% 或匹配元素的坐标、宽高变化超过 4 像素时验收失败。还应检查横向溢出和图片加载情况。可选 ignore_regions 为最多 10 个包含 x、y、width、height 的矩形，只影响像素统计。

查看 passed 判断是否通过。流程成功表示步骤执行完成，验收失败时在 evidence 节点取得 ZIP，解压后打开 index.html，按视口查看参考、复刻和差异图。report.json 包含热点和元素变化。可用 site.design_tokens 提取参考页样式，在项目里调整后重新运行。流程不会自动改写或发布网站。

渲染需要启用浏览器功能并安装 Playwright 与 Chromium。页面脚本、外部依赖和服务工作线程受限，只加载授权目录内的静态资源。单页资源读取上限 32 MiB。单视口像素对比可用同尺寸 PNG、JPEG 或 WebP 作参考，布局和多视口验收使用 HTML。视口示例为 {"width":390,"height":844}。截图只覆盖当前视口，动态交互需另行验证。

## 其他模板

- site-batch 接收 pages 路径数组，逐页检查最多十页，检查结果中的 truncated 表示是否截断。
- workflow-review 接收 path，如 workflow.json。并行分析执行层次、工具和输入需求以及配置风险，不运行被检查的工作流。层次表示依赖关系，实际执行受分支和审批影响。
- api-regression 接收 path 和 cases，分别指向本地 OpenAPI 定义与测试用例。先检查响应示例，有可用示例且无问题时才生成测试报告。

## 修复复验

先调用 site.repair_plan，传入 reference 和 candidate 两个 HTML 相对路径。按视口查看 fixes。adjust_xywh 依次表示元素的横坐标、纵坐标、宽、高需要调整的像素数，target_styles 给出目标样式。先处理资源和溢出，再调整布局。工具不会改写代码。

保存修复前版本后，把 [复验工作流](site-repair.json) 复制到新建工作流的 JSON 编辑器。为执行 Agent 授权 site.repair_verify 和 site.delivery_check。运行输入示例为

```json
{"agent":"替换为执行 Agent ID","reference":"reference/index.html","before":"old/index.html","candidate":"new/index.html"}
```

两个检查并行执行。verified 要求修复后达到阈值且每个视口的变化像素数、最大偏移、溢出、损坏图片数和已记录缺失资源数均未增加。ready 要求三个视口没有溢出和已检测到的资源问题，且通过以下两项基础检查。两个值都为真才建议进入人工验收。

- site.seo_check 检查标题、描述、viewport 和一级标题。
- site.accessibility 检查页面语言、图片替代文本属性与常见表单标签。仅做静态筛查，无法判定内容质量或完整的无障碍合规性。


## 工具参数

|工具|用途|主要参数|目录权限|
|---|---|---|---|
|site.snapshot|生成本地静态网页指定视口截图|path viewport|编辑|
|site.layout|提取元素位置字号颜色与间距|path viewport|读取|
|site.design_tokens|从页面提取颜色字体间距等设计变量CSS|path viewport|编辑|
|site.responsive|多视口检查横向溢出和资源缺失|path|读取|
|site.visual_diff|量化截图像素变化并定位差异区域|reference candidate viewport|读取|
|site.layout_diff|对比两个HTML页面元素边界和样式|reference candidate viewport|读取|
|site.diff_image|输出标记差异的PNG|reference candidate viewport|编辑|
|site.regression|对比手机平板桌面三个视口|reference candidate|读取|
|site.report|生成多视口对照图差异图及验收报告ZIP|reference candidate|编辑|
|site.assets|核对HTML静态依赖清单|path|读取|
|workflow.validate|校验工作流定义并统计节点与边|path|读取|
|workflow.plan|分析并行层次条件分支与汇聚|path|读取|
|workflow.requirements|列出工作流所需输入工具与执行主体|path|读取|
|workflow.lint|检查重试循环审批和分支配置风险|path|读取|
|workflow.diff|比较两份工作流节点与连线变化|paths|读取|
|workflow.diagram|导出工作流Mermaid图源码|path|编辑|
|workflow.normalize|展开工作流简写并导出规范JSON|path|编辑|
