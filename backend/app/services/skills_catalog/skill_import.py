"""Skill metadata parsing adapted from Octop 3935f843.

Copyright (c) 2026 Octop. See docs/features/tools/local-skill-import.md for the MIT license.
"""

import re

import yaml
from pydantic import ValidationError

from app.core.errors import AppError, ErrorCode
from app.schemas.dto import SkillCreate

_CLOSING_FENCE = re.compile(r"^---[ \t]*$", re.MULTILINE)
_MAX_HEADER_CHARS = 4096


def _strip_preamble(markdown: str) -> str:
    remaining = markdown.removeprefix("\ufeff").lstrip()
    while remaining.startswith("<!--"):
        _, close, remaining = remaining.partition("-->")
        if not close:
            return ""
        remaining = remaining.lstrip()
    return remaining


def parse_skill_markdown(markdown: str) -> SkillCreate:
    text = _strip_preamble(markdown.replace("\r\n", "\n"))
    opening, _, remaining = text.partition("\n")
    closing = _CLOSING_FENCE.search(remaining)
    if opening.rstrip() != "---" or closing is None:
        raise AppError(
            ErrorCode.VALIDATION_ERROR, "技能文件缺少 YAML 文件头", status_code=422
        )
    if closing.start() > _MAX_HEADER_CHARS:
        raise AppError(ErrorCode.VALIDATION_ERROR, "技能文件头过长", status_code=422)

    try:
        metadata = yaml.safe_load(remaining[:closing.start()])
        if not isinstance(metadata, dict):
            raise ValueError("Expected a YAML mapping")
        return SkillCreate(
            name=metadata.get("name"),
            description=metadata.get("description", ""),
            instructions=remaining[closing.end():].strip(),
        )
    except (yaml.YAMLError, ValidationError, ValueError, RecursionError) as exc:
        raise AppError(
            ErrorCode.VALIDATION_ERROR,
            "技能文件头或正文无效，请检查 name、description 和指令正文",
            status_code=422,
        ) from exc
