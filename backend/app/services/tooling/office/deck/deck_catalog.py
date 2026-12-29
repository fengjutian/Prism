"""Public contracts for presentation design and delivery."""

from copy import deepcopy

TOOLS = {
    "ppt.plan": ("按主题、听众、场景和时长规划故事线、讲解节奏和答辩问题", "", True),
    "ppt.storyboard": ("将要点编排为逐页标题、布局、讲稿与配图建议", "", True),
    "ppt.template_list": ("列出可用主题、配色和页面布局", "", True),
    "ppt.apply_theme": ("批量应用配色和字体，可传提取的 palette", "path", False),
    "ppt.extract_theme": ("读取母版、字体、色板、页脚和品牌图片位置", "path", True),
    "ppt.resize": ("调整画布并等比缩放内容，保留可编辑对象", "path", False),
    "ppt.diagram": ("追加原生可编辑流程、架构、时间轴、鱼骨或金字塔图", "path", False),
    "ppt.infographic": ("追加可编辑指标卡、矩阵或步骤信息图", "path", False),
    "ppt.illustrate": (
        "将生成或上传的图片裁切并适配至指定页面，picture 可用 picture_artifact_id",
        "path picture",
        False,
    ),
    "ppt.chart_from_excel": ("从 Excel 首列类别和数值列创建可编辑图表，baseline 可指定目标 PPT", "path", False),
    "ppt.ai_review": ("渲染最多六页联系表供当前视觉模型评审，必须看到图片后才能评价", "path", False),
    "ppt.beautify": ("批量美化并保留母版，支持指定页面和排版", "path", False),
    "ppt.compare": ("对比两个版本的页面，按原稿和新版顺序传入", "paths", False),
    "ppt.regenerate_slide": ("局部改稿、双语替换、讲稿、页面重排与切换效果", "path", False),
    "ppt.finalize": ("渲染验收，通过后生成最终文件，未通过只返回问题", "path", False),
}

THEMES = {
    "business": "F7FAFC 142D4A 00776D",
    "dark": "102139 F1F6FF 71E4D3",
    "academic": "FFFDF6 272522 843A26",
    "navy": "FFFFFF 102443 215DA2",
    "forest": "F1F7EF 1B3527 216844",
    "ink": "F5F4F2 252525 555555",
    "clay": "FFF6EE 43271D A23619",
    "mint": "E7F8F3 123936 006459",
    "plum": "251630 FFF8FF ECB4ED",
    "ocean": "062D46 EFFBFF 7CD8FA",
    "gold": "221E15 FFF6DA E7C468",
    "coral": "FFF8F5 462735 B82F47",
    "slate": "EFF3F6 293D51 315F7D",
    "science": "F4F8FF 142355 3148AA",
    "wine": "381528 FFEAF4 F0ADC1",
    "editorial": "FAF7F0 211D1A 903B18",
    "indigo": "201F4F F7F5FF B9BBFF",
    "sky": "EDF9FF 0F3642 005C86",
    "olive": "FAFBEF 353619 566422",
    "graphite": "191D22 F8FAFD B4D8F3",
    "ruby": "FFFFFF 2D1A20 A31636",
}
# Title rectangle and body rectangle as fractions of the canvas.
GRIDS = {
    "cover": ((0.08, 0.19, 0.84, 0.27), (0.08, 0.52, 0.84, 0.34)),
    "report": ((0.06, 0.06, 0.88, 0.16), (0.06, 0.26, 0.88, 0.67)),
    "sidebar": ((0.05, 0.13, 0.30, 0.72), (0.39, 0.09, 0.56, 0.82)),
    "reverse": ((0.65, 0.13, 0.30, 0.72), (0.05, 0.09, 0.56, 0.82)),
    "quote": ((0.12, 0.60, 0.76, 0.24), (0.12, 0.12, 0.76, 0.43)),
    "feature": ((0.06, 0.08, 0.88, 0.35), (0.28, 0.48, 0.66, 0.43)),
    "summary": ((0.06, 0.70, 0.88, 0.22), (0.06, 0.06, 0.88, 0.60)),
    "brief": ((0.07, 0.07, 0.65, 0.24), (0.15, 0.35, 0.78, 0.58)),
    "portrait": ((0.08, 0.04, 0.84, 0.21), (0.12, 0.29, 0.76, 0.65)),
    "caption": ((0.06, 0.08, 0.88, 0.18), (0.06, 0.32, 0.45, 0.57)),
}
VARIANTS = {
    "standard": (0, 0),
    "inset": (0.04, 0.04),
    "wide": (-0.025, 0),
    "compact": (0.07, 0.07),
    "narrow": (0.10, 0),
}
LAYOUTS = [f"{grid}-{variant}" for grid in GRIDS for variant in VARIANTS]
PAGE = {"type": "integer", "minimum": 1, "maximum": 100}
RATIO = {"type": "string", "enum": ["16:9", "4:3", "16:10", "9:16", "1:1"]}
LAYOUT = {"type": "string", "enum": LAYOUTS}
THEME = {"type": "string", "enum": list(THEMES)}
PAGES = {"type": "array", "items": PAGE, "minItems": 1, "maxItems": 100, "uniqueItems": True}


def string(limit=160):
    return {"type": "string", "minLength": 1, "maxLength": limit}


def choices(*values):
    return {"type": "string", "enum": list(values)}


def configure(name, schema):
    schema = deepcopy(schema)
    props = schema["properties"]
    required = schema["required"]
    if name in {"ppt.plan", "ppt.storyboard"}:
        props.update(
            theme=THEME,
            topic=string(300),
            audience=string(),
            occasion=string(),
            minutes={"type": "integer", "minimum": 1, "maximum": 180},
            points={"type": "array", "items": string(500), "minItems": 1, "maxItems": 28},
            language=choices("zh", "en"),
        )
        required.append("topic")
    if name in {
        "ppt.apply_theme",
        "ppt.beautify",
        "ppt.diagram",
        "ppt.infographic",
        "ppt.chart_from_excel",
        "ppt.regenerate_slide",
    }:
        props.update(
            theme=THEME,
            font=string(80),
            palette={
                "type": "array",
                "items": {"type": "string", "pattern": "^[0-9a-fA-F]{6}$"},
                "minItems": 3,
                "maxItems": 3,
            },
        )
    if name in {"ppt.apply_theme", "ppt.beautify", "ppt.ai_review"}:
        props["pages"] = {**PAGES, "maxItems": 6 if name == "ppt.ai_review" else 100}
    if name in {"ppt.beautify", "ppt.regenerate_slide"}:
        props["layout"] = LAYOUT
    if name in {"ppt.regenerate_slide", "ppt.illustrate"}:
        props["page"] = PAGE
        required.append("page")
    if name == "ppt.apply_theme":
        props.update(
            baseline=string(512), logo_sha256={"type": "string", "pattern": "^[0-9a-f]{64}$"}, footer=string(120)
        )
    if name == "ppt.resize":
        props.update(aspect_ratio=RATIO)
        required.append("aspect_ratio")
    if name in {"ppt.diagram", "ppt.infographic"}:
        props.update(title=string(), items={"type": "array", "minItems": 2, "maxItems": 8, "items": string(80)})
        props["kind"] = (
            choices("flow", "timeline", "pyramid", "architecture", "fishbone")
            if name == "ppt.diagram"
            else choices("metrics", "matrix", "steps")
        )
        required.extend(["title", "items", "kind"])
    if name == "ppt.illustrate":
        props["fit"] = choices("cover", "contain")
    if name == "ppt.chart_from_excel":
        props.update(
            sheet=string(),
            title=string(),
            baseline=string(512),
            kind=choices("auto", "column", "bar", "pie", "line"),
        )
    if name == "ppt.compare":
        props["paths"] = {**props["paths"], "minItems": 2, "maxItems": 2}
        props.update(page=PAGE, after_page=PAGE)
    if name == "ppt.regenerate_slide":
        props.update(
            title=string(300),
            text=string(3000),
            replacements={
                "type": "array",
                "minItems": 1,
                "maxItems": 48,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["original", "replacement"],
                    "properties": {"original": string(4000), "replacement": string(4000)},
                },
            },
            notes=string(4000),
            bilingual={"type": "boolean"},
            move_to=PAGE,
            transition=choices("fade", "wipe", "push", "none"),
            build=choices("appear", "none"),
        )
        required.remove("page")
        props["edits"] = {
            "type": "array",
            "minItems": 1,
            "maxItems": 100,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["page"],
                "properties": {
                    k: props[k]
                    for k in (
                        "page",
                        "title",
                        "text",
                        "replacements",
                        "notes",
                        "bilingual",
                        "layout",
                        "transition",
                        "build",
                    )
                },
            },
        }
        schema["oneOf"] = [{"required": ["page"]}, {"required": ["edits"]}]
    if name == "ppt.finalize":
        props.update(expected_pages=PAGE, require_notes={"type": "boolean"}, aspect_ratio=RATIO)
    schema["required"] = list(dict.fromkeys(required))
    return schema
