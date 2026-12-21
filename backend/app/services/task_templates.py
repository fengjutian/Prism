"""Built-in task entry templates for the workspace."""

from __future__ import annotations

from typing import Any

TASK_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "write-document",
        "title": "写文档",
        "description": "从材料起草报告、方案、周报或会议纪要，产出可下载文档。",
        "prompt": (
            "1. 请先阅读我提供的材料，确认文档类型、目标读者、用途、篇幅和格式要求。\n"
            "2. 先列提纲，标出缺失的事实或数据。等我确认后再写正文，把关键结论放在开头。\n"
            "3. 核对人名、日期、数字和引用，检查标题层级、表格与分页，交付可编辑的 Word 文档。"
        ),
        "skills": ["document-authoring"],
        "budget": {"searches": 0, "images": 0, "video_seconds": 0},
    },
    {
        "id": "make-deck",
        "title": "做 PPT",
        "description": "先定大纲再生成 16:9 演示文稿，含图表与讲稿。",
        "prompt": (
            "1. 请确认演讲主题、听众、时长、希望听众采取的行动和品牌模板。默认制作 8–12 页的 16:9 PPT。\n"
            "2. 先给逐页大纲，每页写出一个核心观点、支撑材料和配图建议。等我确认后再制作。\n"
            "3. 为数据图表标明来源，逐页附讲稿。渲染关键页，检查文字遮挡和图表可读性，交付可编辑的 PPTX。"
        ),
        "skills": ["deck-authoring"],
        "budget": {"searches": 0, "images": 4, "video_seconds": 0},
    },
    {
        "id": "visual-and-video",
        "title": "画图与视频",
        "description": "做数据图、DOT 示意图、生成图片或幻灯片视频。",
        "prompt": (
            "1. 请确认主题、发布场景和素材，选定数据图、流程图、插画或视频，明确尺寸、风格和时长。\n"
            "2. 先给构图草案或分镜。数据图注明单位和来源，视频列出每个镜头的画面、字幕和时长。\n"
            "3. 等我确认后生成成品，检查文字、画面裁切和字幕同步，按约定格式导出并附可用的源文件。"
        ),
        "skills": ["chart-authoring"],
        "budget": {"searches": 0, "images": 4, "video_seconds": 60},
    },
    {
        "id": "market-research",
        "title": "市场调研",
        "description": "多路检索、证据表与可回源报告。",
        "prompt": (
            "1. 请先确认要支持的决策、目标市场、地区、客户群和时间范围。\n"
            "2. 对比市场规模、增长趋势和主要竞品的定价与定位。用独立来源交叉验证，说明统计口径差异。\n"
            "3. 交付调研报告和证据表，列出原文链接、发布日期和检索时间。"
            "区分事实与估算，给出机会、风险和下一步建议。"
        ),
        "skills": ["market-research"],
        "budget": {"searches": 12, "images": 2, "video_seconds": 0},
    },
]

__all__ = ["TASK_TEMPLATES"]
