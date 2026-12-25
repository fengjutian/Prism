"""Local website checks and workflow analysis. No arbitrary code or network targets."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ToolFamily:
    category: str
    kit: str
    keywords: str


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

# Exact membership prevents unrelated tools sharing a namespace from joining a grant kit.
FAMILY_BY_NAME = {name: FAMILIES[name.split(".", 1)[0]] for name in TOOLS}
KIT_SIZES = {
    family.kit: sum(item.kit == family.kit for item in FAMILY_BY_NAME.values()) for family in FAMILIES.values()
}
SEARCH_ALIASES = {
    name: (
        description,
        name.replace(".", " ").replace("_", " "),
        "网站复刻 无障碍" if name == "site.accessibility" else FAMILY_BY_NAME[name].keywords,
    )
    for name, (description, _, _) in TOOLS.items()
}
RENDER = {n for n in TOOLS if n.startswith("site.") and n != "site.assets"}
PATH = {"type": "string", "minLength": 1, "maxLength": 512}
FIELDS = {
    "before": PATH,
    "reference": PATH,
    "candidate": PATH,
    "viewport": {
        "type": "object",
        "properties": {
            "width": {"type": "integer", "minimum": 240, "maximum": 1920},
            "height": {"type": "integer", "minimum": 240, "maximum": 1440},
        },
        "required": ["width", "height"],
        "additionalProperties": False,
    },
}


def constrain(name, props):
    if name == "workflow.diff":
        props["paths"] = {"type": "array", "items": PATH, "minItems": 2, "maxItems": 2}
    if name in RENDER and "candidate" in props:
        props["tolerance"] = {"type": "integer", "minimum": 0, "maximum": 100, "default": 12}
        props["max_ratio"] = {"type": "number", "minimum": 0, "maximum": 1, "default": 0.01}
        props["max_shift"] = {"type": "number", "minimum": 0, "maximum": 100, "default": 4}
        if name != "site.layout_diff":
            props["ignore_regions"] = {
                "type": "array",
                "maxItems": 10,
                "items": {
                    "type": "object",
                    "properties": {
                        k: {"type": "integer", "minimum": 0 if k in ("x", "y") else 1, "maximum": 4096}
                        for k in ("x", "y", "width", "height")
                    },
                    "additionalProperties": False,
                    "required": ["x", "y", "width", "height"],
                },
            }
