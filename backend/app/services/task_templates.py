"""Built-in task entry templates for the workspace."""

from __future__ import annotations

from typing import Any

TASK_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "write-document",
        "title": "写文档",
        "description": "从材料起草报告、方案、周报或会议纪要，产出可下载文档。",
        "prompt": (
            "请帮我写一份正式文档。先向我确认：文档类型、读者、篇幅、"
            "是否有模板或参考附件；确认后再开始写，并在交付前做视觉核对。"
        ),
        "skills": ["document-authoring"],
        "budget": {"searches": 0, "images": 0, "video_seconds": 0},
    },
    {
        "id": "make-deck",
        "title": "做 PPT",
        "description": "先定大纲再生成 16:9 演示文稿，含图表与讲稿。",
        "prompt": (
            "请帮我把主题做成一份 8–12 页的 16:9 PPT。先确认给谁看、讲多久、页数，"
            "给我大纲；确认后生成、渲染关键页并做视觉核对。"
        ),
        "skills": ["deck-authoring"],
        "budget": {"searches": 0, "images": 4, "video_seconds": 0},
    },
    {
        "id": "visual-and-video",
        "title": "画图与视频",
        "description": "做数据图、DOT 示意图、生成图片或幻灯片视频。",
        "prompt": (
            "请帮我把主题做成可视化内容。先确认要数据图、示意图、生成图片还是视频，"
            "以及尺寸/时长；再按可用工具生成并交付。"
        ),
        "skills": ["chart-authoring"],
        "budget": {"searches": 0, "images": 4, "video_seconds": 60},
    },
    {
        "id": "market-research",
        "title": "市场调研",
        "description": "多路检索、证据表与可回源报告。",
        "prompt": (
            "请对以下市场/行业做调研：先确认范围与决策问题；再用多路检索交叉验证，"
            "输出带来源、抓取时间和证据表的报告。"
        ),
        "skills": ["market-research"],
        "budget": {"searches": 12, "images": 2, "video_seconds": 0},
    },
]

__all__ = ["TASK_TEMPLATES"]
