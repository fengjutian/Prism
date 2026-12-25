from .tool_family import ToolFamily

FAMILIES = {
    "site": ToolFamily("browser", "websiteReview", "网站复刻 视觉验收"),
    "workflow": ToolFamily("automation", "workflowReview", "工作流 编排"),
}

TOOLS = {
    "site.repair_plan": ("按视口定位复刻偏差并生成修复清单", "reference candidate", True),
    "site.repair_verify": ("对比修复前后页面与参考页的差异", "reference before candidate", True),
    "site.delivery_check": ("检查三种视口的交付质量与页面元数据", "path", True),
    "site.seo_check": ("检查标题描述主标题与移动视口声明", "path", True),
    "site.accessibility": ("检查语言图片替代文本和表单标签", "path", True),
    "site.snapshot": ("生成本地静态网页指定视口截图", "path viewport", False),
    "site.layout": ("提取元素位置字号颜色与间距", "path viewport", True),
    "site.design_tokens": ("从页面提取颜色字体间距等设计变量CSS", "path viewport", False),
    "site.responsive": ("多视口检查横向溢出和资源缺失", "path", True),
    "site.visual_diff": ("量化截图像素变化并定位差异区域", "reference candidate viewport", True),
    "site.layout_diff": ("对比两个HTML页面元素边界和样式", "reference candidate viewport", True),
    "site.diff_image": ("输出标记差异的PNG", "reference candidate viewport", False),
    "site.regression": ("对比手机平板桌面三个视口", "reference candidate", True),
    "site.report": ("生成多视口对照图差异图及验收报告ZIP", "reference candidate", False),
    "site.assets": ("核对HTML静态依赖清单", "path", True),
    "workflow.validate": ("校验工作流定义并统计节点与边", "path", True),
    "workflow.plan": ("分析并行层次条件分支与汇聚", "path", True),
    "workflow.requirements": ("列出工作流所需输入工具与执行主体", "path", True),
    "workflow.lint": ("检查重试循环审批和分支配置风险", "path", True),
    "workflow.diff": ("比较两份工作流节点与连线变化", "paths", True),
    "workflow.diagram": ("导出工作流Mermaid图源码", "path", False),
    "workflow.normalize": ("展开工作流简写并导出规范JSON", "path", False),
}

KEYWORD_OVERRIDES = {"site.accessibility": "网站复刻 无障碍"}
