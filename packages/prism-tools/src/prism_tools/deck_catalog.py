"""Deck / PPT studio tool contracts.

These tools are executed by the host (the backend's office/deck pipeline), not by
prism-tools itself, so they are host-only: prism declares the contract
(description / argument keys / read-only) so that the catalog, the search
intents and the agent tool center all know these tools exist. The
implementations stay in the host.

The contract lives here so there is exactly one source of truth; the backend
reads it back instead of keeping its own copy of the same text.
"""

# name: (description, argument keys, read_only)
TOOLS: dict[str, tuple[str, str, bool]] = {
    "ppt.ai_review": (
        "渲染最多六页联系表供当前视觉模型评审，必须看到图片后才能评价",
        "path",
        False,
    ),
    "ppt.apply_theme": (
        "批量应用配色和字体，可传提取的 palette",
        "path",
        False,
    ),
    "ppt.auto_fix": (
        "修复排版。render_check=true 开启渲染复检，可传 reviews 和 source_sha256，最多三轮",
        "path",
        False,
    ),
    "ppt.auto_layout": (
        "对齐并等距分布页面元素，可用 pages 指定页码",
        "path",
        False,
    ),
    "ppt.batch_notes": (
        "按页码批量写入讲稿，保留未指定页面",
        "path",
        False,
    ),
    "ppt.beautify": (
        "批量美化并保留母版，支持指定页面和排版",
        "path",
        False,
    ),
    "ppt.chart_from_excel": (
        "从 Excel 首列类别和数值列创建可编辑图表，baseline 可指定目标 PPT",
        "path",
        False,
    ),
    "ppt.compare": (
        "对比两个版本的页面，按原稿和新版顺序传入",
        "paths",
        False,
    ),
    "ppt.content_reduce": (
        "从原文提取关键句并保留数字、风险与限制，返回原文讲稿",
        "text",
        True,
    ),
    "ppt.create_deck": (
        "一次提交完整 slides，生成可编辑 PPT。每页含 title、text、notes。blocks、visual、elements 最多选一个。"
        "图文混排仅用 elements，文字用 kind=text、text、box，图形用 kind=visual、visual、box。"
        "box=[x,y,w,h]，y≥0.20，y+h≤0.94。勿生成测试文件。先读 validation，失败勿原样重试。",
        "slides",
        False,
    ),
    "ppt.design_memory": (
        "读取当前用户保存的 PPT 品牌、素材引用和设计偏好",
        "",
        True,
    ),
    "ppt.diagram": (
        "追加原生可编辑流程、架构、时间轴、鱼骨或金字塔图",
        "path",
        False,
    ),
    "ppt.extract_theme": (
        "读取母版、字体、色板、页脚和品牌图片位置",
        "path",
        True,
    ),
    "ppt.finalize": (
        "渲染验收，通过后生成最终文件，未通过只返回问题",
        "path",
        False,
    ),
    "ppt.icon_library": (
        "按中文类别或英文图标名检索本地图标",
        "",
        True,
    ),
    "ppt.illustrate": (
        "将生成或上传的图片裁切并适配至指定页面，picture 可用 picture_artifact_id",
        "path picture",
        False,
    ),
    "ppt.infographic": (
        "追加可编辑指标卡、矩阵或步骤信息图",
        "path",
        False,
    ),
    "ppt.layout_candidates": (
        "根据内容块生成多个版式候选并按适配度排序",
        "slides",
        True,
    ),
    "ppt.plan": (
        "按主题、听众、场景和时长规划故事线、讲解节奏和答辩问题",
        "",
        True,
    ),
    "ppt.regenerate_slide": (
        "局部改稿、双语替换、讲稿、页面重排与切换效果",
        "path",
        False,
    ),
    "ppt.render": (
        "逐页渲染 PNG，指定 page 返回单图，否则返回 ZIP",
        "path",
        False,
    ),
    "ppt.resize": (
        "调整画布并等比缩放内容，保留可编辑对象",
        "path",
        False,
    ),
    "ppt.save_design": (
        "按用户明确要求保存或删除个人 PPT 品牌、素材引用和设计偏好",
        "",
        False,
    ),
    "ppt.storyboard": (
        "将要点编排为逐页标题、布局、讲稿与配图建议",
        "",
        True,
    ),
    "ppt.template_list": (
        "列出可用主题、配色和页面布局",
        "",
        True,
    ),
    "ppt.validate": (
        "交付验收，核对页数、比例、讲稿及渲染质量",
        "path",
        True,
    ),
    "ppt.visual_review": (
        "逐页渲染检查空白、裁切、文字可读性与布局",
        "path",
        True,
    ),
}
# Which backend module owns each tool. The grouping is part of the backend's
# pipeline structure, but it is recorded here so the backend can rebuild its
# own per-module views from TOOLS without duplicating the contract text.
PLANNING: tuple[str, ...] = (
    "ppt.plan",
    "ppt.storyboard",
    "ppt.template_list",
    "ppt.apply_theme",
    "ppt.extract_theme",
    "ppt.resize",
    "ppt.diagram",
    "ppt.infographic",
    "ppt.illustrate",
    "ppt.chart_from_excel",
    "ppt.ai_review",
    "ppt.beautify",
    "ppt.compare",
    "ppt.regenerate_slide",
    "ppt.finalize",
)

EXTRA_PIPELINE: tuple[str, ...] = (
    "ppt.create_deck",
    "ppt.batch_notes",
    "ppt.auto_layout",
    "ppt.auto_fix",
    "ppt.render",
    "ppt.visual_review",
    "ppt.validate",
)

STUDIO: tuple[str, ...] = (
    "ppt.icon_library",
    "ppt.content_reduce",
    "ppt.design_memory",
    "ppt.save_design",
    "ppt.layout_candidates",
)
